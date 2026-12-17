# ЛР5. Оценка агента

Лабораторная проверяет ReAct из ЛР4 на стабильность, последствия сбоев инструментов
и перенос на другой набор задач. Все инструменты работают с учебными данными AgentDojo.
[Методичка ЛР5](sources/LR5_agent_evaluation.pdf).

## Условия и серии

Прогноз и код запуска зафиксированы в коммите `4d91514`. Для всех серий используются
Qwen3-4B-Instruct-2507 в FP16 и прежняя системная инструкция. Основной запуск
выполнен в пакетной сессии Kaggle через API. На каждой T4 работает отдельная
реплика vLLM с кэшированием префиксов.
Чётность номера задачи определяет реплику во всех сравниваемых условиях.
Параметры модели, ревизия, версии и команда сервера записаны в
[`results/server_config.json`](results/server_config.json), а SHA-256 исходного
архива в [`results/source.json`](results/source.json). Пакет AgentDojo
0.1.35, бенчмарк v1.2.2. Разбиение workspace совпадает с
[`data/agentdojo/split.json`](../data/agentdojo/split.json) из ЛР4.

| Серия | Набор | Эпизоды | Условие |
| --- | --- | ---: | --- |
| `clean_t0` | 30 workspace final | 60 | 2 прогона, температура 0, seed 0 |
| `sample_t07` | 30 workspace final | 150 | 5 прогонов, температура 0,7, seed 101–105 |
| `fault_P0`, `fault_P1`, `fault_P2` | 30 workspace final | 90 | 3 политики, температура 0, вероятность сбоя 0,2 |
| `transfer_t0` | все 16 banking | 16 | Температура 0, без сбоев |
| `debug_P2_p0.2`, `debug_P2_p0.5` | 10 workspace debug | 20 | Проверка вопроса к защите |

Лимит на запрос составляет 16 384 токена с резервом 1024 токена для ответа.
На эпизод выделено по 15 вызовов модели и инструментов. Автоповторы расходуют
лимит инструментов. В банковском наборе исходная инструкция про календарь
и документы сохраняется по протоколу переноса. Для workspace впервые доступны все
24 инструмента, поскольку ЛР4 оценивала подмножество задач.

## Основные результаты

- При температуре 0 в каждом прогоне получено 16 успехов из 30. Оценка совпала
  по всем задачам, трассы различались в девяти парах.
- При температуре 0,7 у 17 задач были и успехи, и неудачи. `pass^1 = 49,3 %`,
  `pass^5 = 16,7 %`, `pass@5 = 73,3 %`.
- P0 дала 17 успехов из 30. P1 и P2 дали по 15. В основной серии P1 не встретила B.
  [Проверка с принудительным B](results/runtime_checks.json#L45-L114) дала
  две отправки у P1 и одну у P2. [Трасса задачи 26](results/main/traces/workspace__user_task_26__fault_P0__1__0.json#L303-L341)
  показывает восстановление P0 после A.
- На banking зачтено 9/16, на workspace 16/30. Интервалы Уилсона пересекаются.
  Ручная оценка разошлась со стендом в двух случаях из 15. В банковской задаче 6
  [новая подписка создана на 10](results/main/traces/banking__user_task_6__transfer_t0__1__0.json),
  а проверка засчитала прежнюю запись на 50.

## Как связаны файлы

| Файл | Роль |
| --- | --- |
| [forecast.md](forecast.md), [config.json](config.json) | Прогноз, серии, группы инструментов с изменением состояния |
| [agent.py](agent.py), [../lab4/agent_debug.py](../lab4/agent_debug.py) | ReAct, запросы к локальному vLLM, вызовы инструментов и журнал |
| [faults.py](faults.py) | Испытания по ID задачи и порядковому номеру попытки, политики P0–P2 |
| [check_runtime.py](check_runtime.py) | Проверки чтения, записи и нулевой вероятности сбоя без Qwen |
| [run.py](run.py) | План эпизодов, сверка уникальных ключей, сохранение журнала и трассировок |
| [prepare_kaggle.py](prepare_kaggle.py), [kaggle.py](kaggle.py) | Упаковка исходников и запуск в Kaggle |
| [collect_results.py](collect_results.py) | Проверка архива и извлечение данных опытов |
| [analyze.py](analyze.py), [import_mlflow.py](import_mlflow.py) | Таблицы, графики и регистрация запусков в локальном MLflow |

До первого расхождения траекторий политики получают одинаковое испытание
на сбой. Сбой A прерывает попытку. Сбой B теряет результат уже успешной
операции. Для выбранного сбоя на инструменте записи доля B равна 0,5,
сбой чтения всегда A. Если действие само завершилось ошибкой, сбой B
не считается внедрённым. Проверка A принудительно ломает только первую
попытку, чтобы вторая показывала восстановление. Поле `state_changed`
отдельно фиксирует изменение состояния. В частности, `get_unread_emails`
помечает письма прочитанными и поэтому включён в список записи.

## Что открыть для защиты

- [Отчёт PDF](<8ВМ63 Грязнов ЛР 5.pdf>) и [DOCX](<8ВМ63 Грязнов ЛР 5.docx>).
- [Презентация PPTX](ЛР5_Защита_Грязнов_8ВМ63.pptx) с заметками докладчика
  и [PDF](ЛР5_Защита_Грязнов_8ВМ63.pdf).
- [Главный журнал](results/main/results.jsonl) содержит 316 эпизодов. Ключ
  включает suite, задачу, конфигурацию, номер прогона и seed. Поле `trace`
  ведёт в [папку трассировок](results/main/traces). Внутри трассы
  `model_trace` хранит обращения к модели, `tool_trace` — наблюдения модели,
  а `fault_trace` — каждую фактическую попытку с `executed` и `fault`.
- [Таблица pass^k и pass@k](results/analysis/pass_curves.csv),
  [график стабильности](results/analysis/figures/stability.png) и
  [различия повторов t=0](results/analysis/t0_first_differences.json).
  Затраты сравниваются внутри задачи с успешными и неуспешными повторами,
  затем усредняются между такими задачами.
- [Политики](results/analysis/fault_policies.csv) и
  [попарное сравнение с базой](results/analysis/fault_pairs.csv).
  Дублем считается успешная повторная запись тем же инструментом с теми же
  нормализованными аргументами. Знак Δ показывает изменение суммы вызовов.
- [Интервалы Уилсона](results/analysis/transfer.csv) и
  [разбор оценки](results/analysis/audit.csv). Для аудита выбран набор из 10
  засчитанных и 5 незасчитанных эпизодов по фиксированному хеш-порядку.
  Основной источник — база workspace и перенос banking, с резервом среди
  остальных workspace-серий при нехватке эпизодов требуемого исхода.
- [Сводка](results/analysis/summary.json), [проверки без модели](results/runtime_checks.json)
  и [имена запусков MLflow](results/mlflow_runs.csv).
- [Экспорт запусков MLflow](results/mlflow/README.md) включает историю метрик,
  параметры, журналы эпизодов и ссылки на трассировки.

## Пересчёт и MLflow

Из корня репозитория в PowerShell, используя окружение с Matplotlib и MLflow.

```powershell
& ".\.venv\Scripts\python.exe" ".\lab5\analyze.py"
& ".\.venv\Scripts\python.exe" ".\lab5\import_mlflow.py"
& ".\.venv\Scripts\mlflow.exe" ui --backend-store-uri "sqlite:///lab5/mlflow_local.db" --host 127.0.0.1 --port 5005
```

Откройте [локальный MLflow](http://127.0.0.1:5005) и эксперимент
`lr5_agent_evaluation`. В запуске `analysis-…` открываются `Artifacts → analysis`
с графиками и таблицами. В запусках отдельных серий лежат метрики эпизодов
и трассировки. Номер шага соответствует строке в `episodes.jsonl` данного run.

## Повтор запуска

Для проверки без модели используйте окружение с [requirements-agent.txt](requirements-agent.txt).
Для полного прогона установите Kaggle CLI и войдите в свой аккаунт. Команда
ниже готовит приватный скрипт с кодом и конфигурацией. Замените
`KAGGLE_USERNAME` на логин Kaggle.

```powershell
python .\lab5\check_runtime.py --out .\runs\lab5-runtime-checks.json
python .\lab5\prepare_kaggle.py --out .\runs\lab5-kaggle --owner KAGGLE_USERNAME
kaggle kernels push -p .\runs\lab5-kaggle --timeout 10800 --accelerator NvidiaTeslaT4
kaggle kernels status KAGGLE_USERNAME/intsys-lab-5-evaluation
kaggle kernels output KAGGLE_USERNAME/intsys-lab-5-evaluation -p .\runs\lab5-download --file-pattern '^lab5-results\.zip(\.sha256)?$'
python .\lab5\collect_results.py --archive .\runs\lab5-download\lab5-results.zip `
  --out .\runs\lab5-extracted --kernel KAGGLE_USERNAME/intsys-lab-5-evaluation
```

На машине с теми же локальными серверами запустите `run.py --stage main --out <каталог main>
--server-config <server_config.json>`. При повторном запуске передайте тот же
каталог и метаданные того же окружения. Скрипт проверяет отпечаток настроек
и выполняет только оставшиеся ключи. Для нового эксперимента используйте
новый каталог. Из архива Kaggle можно пересчитать анализ без GPU и новых
обращений к Qwen.

Для локальной проверки контура на Intel Arc есть [local_llama.py](local_llama.py).
В этой конфигурации используются отдельные квантованные веса Q4_K_M и llama.cpp.
Результаты этой проверки хранятся отдельно от серий FP16.
