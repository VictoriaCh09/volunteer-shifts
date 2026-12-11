import hmac
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from urllib.error import URLError

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from llm import PLACES, TASKS, ask_model, recommend

ROOT = Path(__file__).parent
ACCOUNTS = (
    ('organizer', 'Организатор', 'organizer'),
    ('volunteer', 'Анна Волкова', 'volunteer'),
    ('volunteer2', 'Даниил Соколов', 'volunteer'),
)
DEMO_QUERY = 'Я свободна после 14:00, хочу помогать гостям, желательно в помещении'


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(g.app.config['DATABASE'], timeout=8)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db


def setup(seed):
    connection = db()
    connection.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
    if not seed:
        return
    with connection:
        connection.execute('BEGIN IMMEDIATE')
        if connection.execute('SELECT 1 FROM users LIMIT 1').fetchone():
            return
        for login, name, role in ACCOUNTS:
            password = g.app.config['PASSWORDS'].get(login, '')
            if len(password) < 8:
                raise RuntimeError(f'Задай пароль от 8 символов для {login}')
            connection.execute('INSERT INTO users(login,name,role,password_hash) VALUES (?,?,?,?)',
                               (login, name, role, generate_password_hash(password)))
        day = (date.today() + timedelta(days=7)).isoformat()
        shifts = [
            ('Подготовка площадки', 'setup', 'indoor', '10:00', '12:00', 3),
            ('Встреча гостей', 'guests', 'outdoor', '14:00', '16:00', 3),
            ('Стойка информации', 'guests', 'indoor', '15:00', '17:00', 1),
            ('Развоз инвентаря', 'logistics', 'outdoor', '17:00', '19:00', 2),
        ]
        connection.executemany('INSERT INTO shifts(title,task,place,starts,ends,capacity) '
                               'VALUES (?,?,?,?,?,?)',
                               [(title, task, place, day+'T'+start, day+'T'+end, capacity)
                                for title, task, place, start, end, capacity in shifts])


def get_shifts(user_id):
    return db().execute('''
        SELECT s.*, s.capacity - COUNT(r.user_id) AS free,
          MAX(CASE WHEN r.user_id = ? THEN 1 ELSE 0 END) AS booked
        FROM shifts s LEFT JOIN registrations r ON r.shift_id = s.id
        GROUP BY s.id ORDER BY s.starts, s.id
    ''', (user_id,)).fetchall()


def overlaps(user_id, target):
    return db().execute('''
      SELECT 1 FROM registrations r JOIN shifts s ON s.id = r.shift_id
      WHERE r.user_id = ? AND s.starts < ? AND s.ends > ? LIMIT 1
    ''', (user_id, target['ends'], target['starts'])).fetchone() is not None


def role(required):
    def decorate(handler):
        @wraps(handler)
        def check(*args, **kwargs):
            if g.user is None:
                return redirect(url_for('login'))
            if g.user['role'] != required:
                abort(403)
            return handler(*args, **kwargs)
        return check
    return decorate


def create_app(config=None):
    app = Flask(__name__)
    demo = os.getenv('APP_DEMO', '1') == '1'
    app.config.from_mapping(
        DATABASE=os.getenv('DATABASE_PATH', str(ROOT / 'data' / 'volunteers.db')),
        DEMO=demo, SECRET_KEY=os.getenv('SECRET_KEY') or (secrets.token_hex(32) if demo else None),
        PASSWORDS={login: os.getenv(login.upper() + '_PASSWORD', 'volunteer-demo' if demo else '')
                   for login, _, _ in ACCOUNTS},
        LLM_MODE=os.getenv('LLM_MODE', 'api'),
        LLM_BASE_URL=os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1'),
        LLM_MODEL=os.getenv('LLM_MODEL', ''),
        LLM_API_KEY=os.getenv('LLM_API_KEY', ''),
        DEMO_QUERY=DEMO_QUERY, MAX_CONTENT_LENGTH=16_384, SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE') == '1',
    )
    if config:
        app.config.update(config)
    if not app.config['SECRET_KEY']:
        raise RuntimeError('Задай SECRET_KEY для запуска вне деморежима')
    Path(app.config['DATABASE']).parent.mkdir(parents=True, exist_ok=True)

    @app.teardown_appcontext
    def close_database(_error):
        connection = g.pop('db', None)
        if connection is not None:
            connection.close()

    with app.app_context():
        g.app = app
        setup(seed=True)

    @app.before_request
    def prepare():
        g.app = app
        user_id = session.get('user_id')
        g.user = db().execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone() if user_id else None
        if request.method == 'POST':
            expected = session.get('csrf')
            supplied = request.form.get('csrf', '')
            if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
                abort(400, 'Просроченная форма. Обнови страницу.')

    @app.context_processor
    def template_data():
        def csrf():
            if 'csrf' not in session:
                session['csrf'] = secrets.token_hex(24)
            return session['csrf']
        return dict(csrf=csrf, tasks=TASKS, places=PLACES)

    @app.get('/health')
    def health():
        db().execute('SELECT 1 FROM shifts LIMIT 1').fetchone()
        return {'status': 'ok'}

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if request.method == 'POST':
            user = db().execute('SELECT * FROM users WHERE login=?',
                                (request.form.get('login', '').strip(),)).fetchone()
            if user and check_password_hash(user['password_hash'], request.form.get('password', '')):
                session.clear()
                session['user_id'] = user['id']
                return redirect(url_for('index'))
            flash('Проверь логин и пароль.', 'error')
        return render_template('login.html', demo=app.config['DEMO'])

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('login'))

    @app.route('/', methods=['GET', 'POST'])
    def index():
        if g.user is None:
            return redirect(url_for('login'))
        if g.user['role'] == 'organizer':
            return redirect(url_for('organizer'))
        user_id = g.user['id']
        shifts = get_shifts(user_id)
        query, results = '', None
        if request.method == 'POST':
            query = request.form.get('query', '').strip()
            if not 5 <= len(query) <= 500:
                flash('Напиши от 5 до 500 символов.', 'error')
            else:
                try:
                    preferences = ask_model(query, app.config)
                    eligible = [s for s in shifts if s['free'] > 0 and not s['booked']
                                and not overlaps(user_id, s)]
                    results = recommend(eligible, preferences)
                except (URLError, TimeoutError, OSError, TypeError, KeyError, IndexError):
                    app.logger.warning('Language model request failed')
                    flash('Подбор временно недоступен. Выбери смену в расписании.', 'error')
                except ValueError as error:
                    message = 'Проверь пожелания или выбери смену в расписании.'
                    if app.config['LLM_MODE'] == 'demo' or not app.config['LLM_MODEL']:
                        message = str(error) + '.'
                    flash(message, 'error')
        return render_template('index.html', shifts=shifts, results=results, query=query,
                               demo_query=DEMO_QUERY, demo_llm=app.config['LLM_MODE'] == 'demo')

    @app.get('/mine')
    @role('volunteer')
    def mine():
        return render_template('mine.html', shifts=[s for s in get_shifts(g.user['id']) if s['booked']])

    @app.post('/shifts/<int:shift_id>/register')
    @role('volunteer')
    def register(shift_id):
        connection = db()
        user_id = g.user['id']
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            shift = next((s for s in get_shifts(user_id) if s['id'] == shift_id), None)
            if shift is None:
                abort(404)
            if shift['booked']:
                flash('Ты уже записана на эту смену.', 'error')
            elif shift['free'] <= 0:
                flash('Свободных мест на эту смену уже нет.', 'error')
            elif overlaps(user_id, shift):
                flash('Эта смена пересекается по времени с твоей записью.', 'error')
            else:
                connection.execute('INSERT INTO registrations VALUES (?,?)', (user_id, shift_id))
                flash('Запись на смену сохранена.', 'success')
                return redirect(url_for('mine'))
        return redirect(url_for('index'))

    @app.post('/shifts/<int:shift_id>/cancel')
    @role('volunteer')
    def cancel(shift_id):
        with db() as connection:
            deleted = connection.execute('DELETE FROM registrations WHERE user_id=? AND shift_id=?',
                                         (g.user['id'], shift_id)).rowcount
        if deleted:
            flash('Запись отменена. Место снова доступно.', 'success')
        return redirect(url_for('mine'))

    @app.route('/organizer', methods=['GET', 'POST'])
    @role('organizer')
    def organizer():
        if request.method == 'POST':
            title = request.form.get('title', '').strip()
            task = request.form.get('task')
            place = request.form.get('place')
            try:
                starts = datetime.strptime(request.form.get('starts', ''), '%Y-%m-%dT%H:%M')
                ends = datetime.strptime(request.form.get('ends', ''), '%Y-%m-%dT%H:%M')
                capacity = int(request.form.get('capacity', ''))
                if not (2 <= len(title) <= 90 and task in TASKS and place in PLACES
                        and starts.date() == ends.date() and starts < ends and 1 <= capacity <= 100):
                    raise ValueError
            except ValueError:
                flash('Проверь название, дату, время и количество мест от 1 до 100.', 'error')
            else:
                with db() as connection:
                    connection.execute('INSERT INTO shifts(title,task,place,starts,ends,capacity) '
                                       'VALUES (?,?,?,?,?,?)',
                                       (title, task, place, starts.isoformat(timespec='minutes'),
                                        ends.isoformat(timespec='minutes'), capacity))
                flash('Смена добавлена в расписание.', 'success')
                return redirect(url_for('organizer'))
        names = {}
        people = db().execute('SELECT r.shift_id,u.name FROM registrations r JOIN users u '
                              'ON u.id=r.user_id ORDER BY u.name')
        for person in people:
            names.setdefault(person['shift_id'], []).append(person['name'])
        return render_template('organizer.html', shifts=get_shifts(g.user['id']), names=names)

    return app
