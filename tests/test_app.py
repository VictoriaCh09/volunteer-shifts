import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app import DEMO_QUERY, create_app
from llm import ask_model, parse_preferences


class ApplicationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({
            'TESTING': True, 'DATABASE': str(Path(folder.name) / 'app.db'),
            'SECRET_KEY': 'test-only', 'DEMO': True, 'LLM_MODE': 'demo',
            'PASSWORDS': dict.fromkeys(('volunteer', 'volunteer2', 'organizer'), 'volunteer-demo')
        })
        self.client = self.app.test_client()

    def post(self, url, fields=None, client=None):
        client = client or self.client
        with client.session_transaction() as state:
            csrf = state.get('csrf')
        return client.post(url, data=dict(fields or {}, csrf=csrf), follow_redirects=True)

    def login(self, account='volunteer', client=None):
        client = client or self.client
        client.get('/login')
        response = self.post('/login', dict(login=account, password='volunteer-demo'), client)
        self.assertEqual(response.status_code, 200)
        return response

    def assert_text(self, response, text):
        self.assertIn(text, response.get_data(as_text=True))

    def test_health(self):
        self.assertEqual(self.client.get('/health').json, {'status': 'ok'})

    def test_login_password(self):
        self.client.get('/login')
        self.assert_text(self.post('/login', dict(login='volunteer', password='wrong')), 'Проверь логин')

    def test_csrf_required(self):
        self.login()
        self.assertEqual(self.client.post('/shifts/3/register').status_code, 400)

    def test_organizer_required(self):
        self.login()
        self.assertEqual(self.client.get('/organizer').status_code, 403)

    def test_organizer_creates_shift(self):
        self.login('organizer')
        response = self.post('/organizer', dict(title='Работа с гостями', task='guests', place='indoor',
                                               starts='2029-01-01T10:00', ends='2029-01-01T12:00', capacity='4'))
        self.assert_text(response, 'Смена добавлена')
        self.assert_text(response, '4 из 4 мест')

    def test_organizer_rejects_reversed_times(self):
        self.login('organizer')
        response = self.post('/organizer', dict(title='Ошибка', task='guests', place='indoor',
                                               starts='2029-01-01T12:00', ends='2029-01-01T10:00', capacity='4'))
        self.assert_text(response, 'Проверь название')

    def test_demo_recommendation_ranks_indoor(self):
        self.login()
        response = self.post('/', dict(query=DEMO_QUERY))
        result_section = response.get_data(as_text=True).split('Полное расписание')[0]
        self.assertIn('Подходящие смены', result_section)
        self.assertLess(result_section.index('Стойка информации'), result_section.index('Встреча гостей'))
        self.assertNotIn('Подготовка площадки', result_section)

    def test_book_duplicate_collide_and_cancel(self):
        self.login()
        self.assert_text(self.post('/shifts/3/register'), 'Запись на смену сохранена')
        self.assert_text(self.post('/shifts/3/register'), 'Ты уже записана')
        self.assert_text(self.post('/shifts/2/register'), 'пересекается по времени')
        self.assert_text(self.post('/shifts/3/cancel'), 'Место снова доступно')
        self.assert_text(self.post('/shifts/2/register'), 'Запись на смену сохранена')

    def test_last_place_under_concurrent_requests(self):
        self.login()
        second = self.app.test_client()
        self.login('volunteer2', second)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda client: self.post('/shifts/3/register', client=client)
                                     .get_data(as_text=True), (self.client, second)))
        self.assertEqual(sum('Запись на смену сохранена' in x for x in outcomes), 1)
        self.assertEqual(sum('Свободных мест на эту смену уже нет' in x for x in outcomes), 1)

    def test_model_outage_keeps_schedule(self):
        self.login()
        with patch('app.ask_model', side_effect=TimeoutError):
            response = self.post('/', dict(query=DEMO_QUERY))
        self.assert_text(response, 'Подбор временно недоступен')
        self.assert_text(response, 'Все смены')

    def test_strict_place_filters_other_results(self):
        self.login()
        prefs = parse_preferences(dict(earliest='14:00', place='indoor', place_required=True))
        with patch('app.ask_model', return_value=prefs):
            response = self.post('/', dict(query='Только в помещении после 14:00'))
        results = response.get_data(as_text=True).split('Полное расписание')[0]
        self.assertIn('Стойка информации', results)
        self.assertNotIn('Встреча гостей', results)

    def test_api_contract(self):
        config = dict(LLM_MODE='api', LLM_MODEL='contract-test', LLM_API_KEY='',
                      LLM_BASE_URL='https://example.invalid/v1')
        with patch('llm.urlopen') as transport:
            response = transport.return_value.__enter__.return_value
            response.read.return_value = json.dumps(
                {'choices': [{'message': {'content': '{"earliest":"14:00","place":"indoor","place_required":true}'}}]}
            )
            preferences = ask_model('после 14, в помещении', config)
        self.assertEqual(preferences['place'], 'indoor')
        self.assertFalse(preferences['place_required'])
        sent = transport.call_args.args[0]
        self.assertEqual(sent.full_url, 'https://example.invalid/v1/chat/completions')
        self.assertEqual(json.loads(sent.data)['messages'][1]['content'], 'после 14, в помещении')

    def test_validation_rejects_invalid_time_and_place(self):
        for raw in ({'earliest': '28:00'}, {'place': 'moon'}, {'task_required': 'false'}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_preferences(raw)
