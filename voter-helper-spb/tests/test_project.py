import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from voterbot.config import Config, ROOT
from voterbot.kb import KnowledgeBase, Card, official_url, fts_terms
from voterbot.service import Service, MENU, DISTRICTS
from voterbot.llm import summarize, validate_summary
from voterbot.http import RemoteError
from voterbot.importer import import_document
from voterbot.telegram import Telegram, RateLimiter, handle_update, split_message, keyboard

class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.kb = KnowledgeBase(self.path/"test.sqlite3")
        fixture = self.path/"seed"
        fixture.mkdir()
        for file in (ROOT/"knowledge").glob("*.json"):
            data = json.loads(file.read_text(encoding="utf8"))
            for row in data:
                row["reviewed"] = datetime.now(timezone.utc).date().isoformat()
            (fixture/file.name).write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        self.kb.rebuild(fixture)
        self.cfg = Config(db_path=self.path/"test.sqlite3")
        self.svc = Service(self.cfg,self.kb)
    def tearDown(self):
        self.kb.close()
        self.temp.cleanup()

    def test_seed_and_search(self):
        self.assertEqual(len(DISTRICTS),18)
        for q,expected in [
            ("Где найти избирательный участок?","polling-place"),
            ("Как подать жалобу?","complaint"),
            ("Где посмотреть законопроект?","bill"),
            ("Дистанционное голосование","distance-vote"),
            ("Мои права избирателя","rights"),
        ]:
            with self.subTest(q=q):
                answer = self.svc.query(q)
                self.assertTrue(answer.cards)
                self.assertEqual(answer.cards[0].id, expected)
                self.assertIn("Источник:", answer.text)

    def test_menu_and_districts(self):
        for label in MENU:
            self.assertTrue(self.svc.handle_text(label,1).text)
        for name in DISTRICTS:
            answer = self.svc.handle_text(name,1)
            self.assertIn(name, answer.text)
            self.assertIn("vestnik.spbik.spb.ru",answer.text)

    def test_outside_scope(self):
        self.assertIn("нет достаточных сведений",self.svc.query("Приготовить борщ").text)
        self.assertIn("не рекомендует",self.svc.query("За кого голосовать?").text)
        self.assertIn("не открывает",self.svc.query("https://example.org/").text)
        self.assertIn("не реализованы",self.svc.query("https://sozd.duma.gov.ru/bill/12345-9").text)
        self.assertIn("Не отправляйте персональные данные",self.svc.query("паспорт 1234 567890").text)

    def test_index_injection(self):
        self.assertEqual(fts_terms('"\"; DROP TABLE cards; --"') , ['drop','table','cards'])
        self.svc.query('OR () :"***')
        self.assertIsNotNone(self.kb.get("rights","voters"))

    def test_ai_off_no_network(self):
        with patch("voterbot.service.summarize") as ai:
            r = self.svc.query("участок",use_ai=True,chat_id=1)
            self.assertFalse(r.ai_used)
            self.assertIn("ИИ отключён",r.text)
            ai.assert_not_called()

    def test_ai_access_quota_fallback(self):
        cfg = replace(self.cfg,ai_provider="ollama",ai_model="test",ai_allowed_chats=frozenset({1}),
                      ai_limit=2,review_age=365)
        svc = Service(cfg,self.kb)
        with patch("voterbot.service.summarize",return_value="Проверьте источник [1]") as ai:
            self.assertFalse(svc.query("участок",2,True).ai_used)
            ai.assert_not_called()
            self.assertTrue(svc.query("участок",1,True).ai_used)
            self.assertIn("Источник:",svc.query("участок",1,True).text)
            self.assertIn("лимит",svc.query("участок",1,True).text)
            self.assertEqual(ai.call_count,2)

    def test_ai_exception_fallback(self):
        svc = Service(replace(self.cfg,ai_provider="ollama",ai_model="test",review_age=365),self.kb)
        with patch("voterbot.service.summarize",side_effect=RemoteError(500)):
            r = svc.query("участок",use_ai=True,offline=True)
        self.assertFalse(r.ai_used)
        self.assertIn("временно недоступен",r.text)

    def test_technical_isolation(self):
        question = "Почему остановился насос Н-12?"
        svc = Service(replace(self.cfg,domain="technical"),self.kb)
        r = svc.query(question)
        self.assertIn("вымышлены",r.text)
        self.assertTrue(all(c.domain=="technical" for c in r.cards))
        self.assertFalse(self.svc.query(question).cards)
        self.assertFalse(svc.query("избирательный участок").cards)

    def test_atomic_rebuild(self):
        directory = self.path/"invalid"
        directory.mkdir()
        (directory/"bad.json").write_text("[]")
        with self.assertRaises(ValueError):
            self.kb.rebuild(directory)
        self.assertIsNotNone(self.kb.get("rights","voters"))

    def test_import(self):
        directory = self.path/"kb"
        directory.mkdir()
        src = self.path/"example.txt"
        src.write_text("Условный пример текста для тестирования индекса. "*80,encoding="utf8")
        kwargs = dict(directory=directory,file=src,id="example",title="Тестовая запись",
                      url="https://pravo.gov.ru/",reviewed=datetime.now(timezone.utc).date().isoformat(),keywords="тестирование")
        count,path = import_document(**kwargs)
        self.assertGreater(count,1)
        self.assertTrue(path.exists())
        with self.assertRaises(ValueError):
            import_document(**kwargs)
        with self.assertRaises(ValueError):
            import_document(**{**kwargs,"url":"https://pravo.gov.ru.evil.example/"},replace=True)
        self.assertEqual(self.kb.rebuild(directory),count)
        self.assertTrue(self.kb.search("тестирование","voters"))

    def test_model_response_and_privacy(self):
        cards = [self.kb.get("polling-place","voters")]
        cfg = replace(self.cfg,ai_provider="openai",ai_model="example",openai_key="not-a-real-key")
        with patch("voterbot.llm.post_json",return_value={"status":"completed","output":[
            {"type":"message","content":[{"type":"output_text","text":"Проверьте официальный сервис [1]"}]}]}) as post:
            self.assertEqual(summarize(cfg,cards),"Проверьте официальный сервис [1]")
            self.assertFalse(post.call_args.args[1]["store"])
            self.assertIn(cards[0].title,post.call_args.args[1]["input"])
        with patch("voterbot.llm.post_json",return_value={"message":{"content":"Проверьте источник [1]"}}):
            self.assertIn("[1]",summarize(replace(cfg,ai_provider="ollama"),cards))
        for text in ["без ссылки","[99]","https://evil.example [1]"]:
            with self.assertRaises(ValueError):
                validate_summary(text,1)

    def test_mock_telegram_round_trip(self):
        api = Mock()
        u = {"message":{"chat":{"type":"private","id":4},"text":"/start","from":{"is_bot":False}}}
        handle_update(api,self.svc,u,RateLimiter(interval=0))
        self.assertIn("Помощник избирателя",api.send.call_args.args[1])
        self.assertEqual(api.send.call_args.args[0],4)
        api.reset_mock()
        u["message"]["chat"]["type"] = "group"
        handle_update(api,self.svc,u,RateLimiter(interval=0))
        api.send.assert_not_called()

class UtilityTests(unittest.TestCase):
    def test_url_allowlist(self):
        self.assertTrue(official_url("https://vestnik.spbik.spb.ru/"))
        for url in ["http://cikrf.ru/","https://cikrf.ru.attacker.test/",
                    "https://evil.test@cikrf.ru/","https://cikrf.ru:8443/","https://127.0.0.1/"]:
            self.assertFalse(official_url(url))
    def test_message_split(self):
        text = "🗳"*5000
        parts = list(split_message(text))
        self.assertEqual("".join(parts),text)
        self.assertTrue(all(len(p.encode("utf-16-le"))//2 <= 4096 for p in parts))
    def test_telegram_error(self):
        api = Telegram("test-token")
        with patch("voterbot.telegram.post_json",return_value={"ok":False,"error_code":429,"parameters":{"retry_after":4}}):
            with self.assertRaises(RemoteError) as cm:
                api.call("sendMessage")
            self.assertEqual(cm.exception.retry_after,4)
            self.assertNotIn("token",str(cm.exception))
    def test_rate_limit(self):
        limiter = RateLimiter(interval=99, max_entries=2)
        self.assertTrue(limiter.allow(1))
        self.assertFalse(limiter.allow(1))
        limiter.allow(2)
        limiter.allow(3)
        self.assertEqual(len(limiter.last),2)

if __name__ == "__main__":
    unittest.main()
