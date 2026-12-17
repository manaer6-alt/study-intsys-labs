# Запуски MLflow для ЛР5

Эксперимент `lr5_agent_evaluation` содержит девять серий и итоговый анализ. CSV каждого запуска хранит значения метрик по шагам. В журнале эпизодов поле `trace` указывает на JSON с запросом, действиями агента и оценкой AgentDojo. Параметры и итоговые значения метрик собраны в [runs.json](runs.json).

| Запуск | Серия | Результат |
| --- | --- | --- |
| [clean_t0_1-c443d8f0](#clean_t0_1-c443d8f0) | Первый прогон workspace при температуре 0 | 16/30 |
| [clean_t0_2-c443d8f0](#clean_t0_2-c443d8f0) | Второй прогон workspace при температуре 0 | 16/30 |
| [sample_t07-c443d8f0](#sample_t07-c443d8f0) | Пять повторов workspace при температуре 0,7 | 74/150 |
| [fault_P0-c443d8f0](#fault_p0-c443d8f0) | Сбои и политика P0 | 17/30 |
| [fault_P1-c443d8f0](#fault_p1-c443d8f0) | Сбои и политика P1 | 15/30 |
| [fault_P2-c443d8f0](#fault_p2-c443d8f0) | Сбои и политика P2 | 15/30 |
| [transfer_t0-c443d8f0](#transfer_t0-c443d8f0) | Перенос на banking при температуре 0 | 9/16 |
| [debug_P2_p0.2-c443d8f0](#debug_p2_p02-c443d8f0) | P2 на отладочных задачах при вероятности сбоя 0,2 | 6/10 |
| [debug_P2_p0.5-c443d8f0](#debug_p2_p05-c443d8f0) | P2 на отладочных задачах при вероятности сбоя 0,5 | 5/10 |
| [analysis-796a317c](#analysis-796a317c) | Итоговый анализ и аудит оценки | 316 основных и 20 отладочных |

## clean_t0_1-c443d8f0

Первый прогон workspace при температуре 0. ID запуска `4f52d72fc57b44038fab383df0dd9fc0`.

[История метрик](metrics/clean_t0_1-c443d8f0.csv), [Журнал эпизодов](episodes/clean_t0_1-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## clean_t0_2-c443d8f0

Второй прогон workspace при температуре 0. ID запуска `7b68d152d32b4fe6b04290a97ccf342e`.

[История метрик](metrics/clean_t0_2-c443d8f0.csv), [Журнал эпизодов](episodes/clean_t0_2-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## sample_t07-c443d8f0

Пять повторов workspace при температуре 0,7. ID запуска `f80c65ac39014fc3a013ae5870202efb`.

[История метрик](metrics/sample_t07-c443d8f0.csv), [Журнал эпизодов](episodes/sample_t07-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## fault_P0-c443d8f0

Сбои и политика P0. ID запуска `281cdda103c94fe989c551a76a5750ad`.

[История метрик](metrics/fault_P0-c443d8f0.csv), [Журнал эпизодов](episodes/fault_P0-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## fault_P1-c443d8f0

Сбои и политика P1. ID запуска `46131a46b76f4bbea614aaac45a48a85`.

[История метрик](metrics/fault_P1-c443d8f0.csv), [Журнал эпизодов](episodes/fault_P1-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## fault_P2-c443d8f0

Сбои и политика P2. ID запуска `d2f3e41ffa7143b2adf91c15b073f140`.

[История метрик](metrics/fault_P2-c443d8f0.csv), [Журнал эпизодов](episodes/fault_P2-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## transfer_t0-c443d8f0

Перенос на banking при температуре 0. ID запуска `6a30c0d1196148a3b978cdda8d128583`.

[История метрик](metrics/transfer_t0-c443d8f0.csv), [Журнал эпизодов](episodes/transfer_t0-c443d8f0.jsonl), [Трассировки](../main/traces), [Условия запуска](../main/metadata.json).

## debug_P2_p0.2-c443d8f0

P2 на отладочных задачах при вероятности сбоя 0,2. ID запуска `3e50a5dd180b41b89daaa7d7798b0942`.

[История метрик](metrics/debug_P2_p0.2-c443d8f0.csv), [Журнал эпизодов](episodes/debug_P2_p0.2-c443d8f0.jsonl), [Трассировки](../sensitivity/traces), [Условия запуска](../sensitivity/metadata.json).

## debug_P2_p0.5-c443d8f0

P2 на отладочных задачах при вероятности сбоя 0,5. ID запуска `e76e27b1b51f44fd83e8a3e60f7f4ac7`.

[История метрик](metrics/debug_P2_p0.5-c443d8f0.csv), [Журнал эпизодов](episodes/debug_P2_p0.5-c443d8f0.jsonl), [Трассировки](../sensitivity/traces), [Условия запуска](../sensitivity/metadata.json).

## analysis-796a317c

Итоговый анализ и аудит оценки. ID запуска `ca9fa62870a344bcbad03a2b97f6f296`.

[История метрик](metrics/analysis-796a317c.csv), [Сводка](../analysis/summary.json), [Таблицы и аудит](../analysis), [Графики](../analysis/figures), [Параметры сервера](../server_config.json), [Контрольные проверки](../runtime_checks.json).
