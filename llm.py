"""Convert a volunteer's free-text request to validated search preferences."""

import json
import re
from urllib.request import Request, urlopen

TASKS = {'guests': 'Работа с гостями', 'setup': 'Подготовка площадки',
         'logistics': 'Логистика'}
PLACES = {'indoor': 'В помещении', 'outdoor': 'На улице'}

SYSTEM_PROMPT = """Извлеки только факты о доступности и пожеланиях.
Ответ — JSON с шестью полями. earliest и latest: границы допустимого времени
работы в формате HH:MM. Если граница не названа, пиши null. Не выводи час
из времени мероприятия и не подставляй предположения.
task: guests для работы с гостями, setup для подготовки площадки, logistics
для перевозки и инвентаря. place: indoor или outdoor. Если не сказано — null.
task_required и place_required: true лишь для слова «только» или явного
требования «обязательно» о данном поле. «Хочу» и «желательно»: false.
Примеры:
После 12, желательно на улице → {"earliest":"12:00","latest":null,
"task":null,"place":"outdoor","task_required":false,"place_required":false}
Только в помещении, могу до 19:30 → {"earliest":null,"latest":"19:30",
"task":null,"place":"indoor","task_required":false,"place_required":true}
С 09:00 до 13:00, хочу раскладывать инвентарь → {"earliest":"09:00","latest":"13:00",
"task":"logistics","place":null,"task_required":false,"place_required":false}
Смены и объяснения не добавляй."""



def parse_preferences(raw):
    if not isinstance(raw, dict):
        raise ValueError('Ожидался JSON-объект')
    result = {}
    for key in ('earliest', 'latest'):
        value = raw.get(key)
        if value is not None and not (
            isinstance(value, str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value, re.ASCII)
        ):
            raise ValueError('Неверный формат времени')
        result[key] = value
    for key, allowed in [('task', TASKS), ('place', PLACES)]:
        value = raw.get(key)
        required = raw.get(key + '_required', False)
        if value is not None and (not isinstance(value, str) or value not in allowed):
            raise ValueError('Неизвестный параметр')
        if type(required) is not bool:
            raise ValueError('Неверный признак обязательности')
        result[key] = value
        result[key + '_required'] = required
    if not any(result[key] for key in ('earliest', 'latest', 'task', 'place')):
        raise ValueError('Укажи время, вид задачи или место работы')
    if result['earliest'] and result['latest'] and result['earliest'] >= result['latest']:
        raise ValueError('Время окончания должно быть позже времени начала')
    return result


def ask_model(query, config):
    if config['LLM_MODE'] == 'demo':
        # Reproducible sample for reviewing the interface without an API.
        example = config['DEMO_QUERY']
        if query.strip() != example:
            raise ValueError('В деморежиме доступен запрос из примера под полем')
        return parse_preferences({'earliest': '14:00', 'task': 'guests', 'place': 'indoor'})
    if not config['LLM_MODEL']:
        raise ValueError('Модель ещё не настроена. Можно выбрать смену в расписании')
    body = {
        'model': config['LLM_MODEL'],
        'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                     {'role': 'user', 'content': query}],
        'response_format': {'type': 'json_object'},
        'temperature': 0, 'max_tokens': 220,
    }
    headers = {'Content-Type': 'application/json'}
    if config['LLM_API_KEY']:
        headers['Authorization'] = 'Bearer ' + config['LLM_API_KEY']
    request = Request(config['LLM_BASE_URL'].rstrip('/') + '/chat/completions',
                      data=json.dumps(body).encode(), headers=headers)
    with urlopen(request, timeout=25) as response:
        payload = json.load(response)
    raw = json.loads(payload['choices'][0]['message']['content'])
    preferences = parse_preferences(raw)
    # A model prediction cannot turn a soft preference into a hard filter on its own.
    if not re.search(r'\b(?:только|обязательно|исключительно)\b', query, re.IGNORECASE):
        preferences['task_required'] = False
        preferences['place_required'] = False
    return preferences


def recommend(shifts, preferences):
    ranked = []
    for shift in shifts:
        if preferences['earliest'] and shift['starts'][11:16] < preferences['earliest']:
            continue
        if preferences['latest'] and shift['ends'][11:16] > preferences['latest']:
            continue
        matches, deviations = [], []
        for key, labels, description in [('task', TASKS, 'задача'), ('place', PLACES, 'место')]:
            value = preferences[key]
            if value is None:
                continue
            if shift[key] == value:
                matches.append(labels[value].lower())
            else:
                deviations.append(f'{description}: {labels[shift[key]].lower()}')
        if any(preferences[k + '_required'] and preferences[k] != shift[k] for k in ('task', 'place')):
            continue
        summary = 'Совпадает: ' + ', '.join(matches) + '.' if matches else 'Есть свободное место.'
        if preferences['earliest'] or preferences['latest']:
            summary += ' Подходит по времени.'
        if deviations:
            summary += ' Отличается от пожеланий — ' + ', '.join(deviations) + '.'
        ranked.append((-len(matches), shift['starts'], shift['id'], dict(shift, reason=summary)))
    return [item[-1] for item in sorted(ranked)[:5]]
