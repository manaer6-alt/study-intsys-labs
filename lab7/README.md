# ЛР7. Как обнаружить регрессию агента до выпуска

[Отчёт PDF](8ВМ63%20Грязнов%20ЛР%207.pdf) · [Word](8ВМ63%20Грязнов%20ЛР%207.docx) · [Слайды PDF](ЛР7_Защита_Грязнов_8ВМ63.pdf) · [PowerPoint с заметками](ЛР7_Защита_Грязнов_8ВМ63.pptx) · [Вопросы к защите](defense.md) · [Задание](LR7_mlops_regression.pdf)

**Решение — сохранить базу.** Три повтора на 30 задачах дали по 16 зачётов у базы, 10 после обрезки и 11 после добавления предупреждения. Обе модификации отклонены. Для примера откройте [первое расхождение № 35](results/review.md) и сопоставьте ответ list_files с последующим выбором файла.

|Что показать|Данные|
|---|---|
|Прогноз и зафиксированный запуск|[Прогноз](forecast.md), [манифест](eval/base/manifest.json), [параметры](config.json)|
|Контрольная поломка и стоимость записи|[Сценарий](results/control.json), [10 пар](results/debug.csv)|
|Решение по каждому ID со ссылками на все повторы|[A/A](results/aa.md), [более строгий пересчёт](results/strict.md), [обрезка](results/candidate.md), [предупреждение](results/fourth.md)|
|Код и результаты CI|[Процесс](../.github/workflows/regression.yml), [один PASS и два FAIL](results/ci_runs.md)|
|Расход и расхождения|[Метрики](results/metrics.csv), [по шагам](results/divergences.csv). token_change — разница сумм за три повтора, повторяется у каждого шага одной задачи.|
|MLflow|[Имена запусков](results/runs.csv), [проверка 370 деревьев](results/tree_check.csv)|

## Воспроизведение без GPU

Команды выполняются из корня проекта в отдельной среде Python 3.13. Для чтения сохранённых сводок и работы gate.py достаточно стандартной библиотеки. После повторного импорта в новую SQLite номера запусков будут другими, идентификаторы трасс сохранятся.

~~~powershell
python lab7/analyze.py
python lab7/gate.py lab7/eval/base/summary.json lab7/eval/aa/summary.json --report lab7/results/ci.md
python -m pip install -r lab7/requirements.txt
python -m unittest discover -s lab7 -v
python lab7/control.py
python lab7/track.py 7
python -m mlflow ui --backend-store-uri sqlite:///lab7/mlflow_local.db --host 127.0.0.1 --port 5007
~~~

В эксперименте lr7_regression откройте Traces. По тегам version, task, run можно сопоставить эпизоды. В Runs у analysis лежат файлы анализа. Источники для новой базы — сжатый экспорт записей трасс MLflow 3.17.2 и таблицы. В режиме off сохранены журналы Python без спанов. База и локальные служебные файлы в Git не входят.

## Новый запуск с моделью

Из чистого коммита выполните `python lab7/package.py KAGGLE_USER regression ../job7`. На машине с настроенным Kaggle CLI команда `kaggle kernels push -p ../job7` отправит приватный сценарий с GPU и интернетом. Сценарий разворачивает две реплики при наличии двух T4. Исходная серия выполнена с коммита 11206a3. Для ЛР8 этапы debug и final упаковываются отдельно. Токены доступа в сценарий не включаются.

Архив agent78-regression.zip содержит исходные JSON и mlflow.db. Распакуйте его в отдельный каталог. Для анализа новой серии работайте с копией проекта с пустыми lab7/eval и lab7/results. Скопируйте каталоги версий из архива в lab7/eval, выполните analyze.py и при первом импорте передайте track.py параметр `--source путь/к/mlflow.db`. Для ЛР8 каталоги серий находятся под lab8/eval, а ablation лежит рядом с final. Повторный запуск изменит время, идентификаторы и потенциально ответы.

[Методичка](https://github.com/dm780009/intsys/blob/main/LR7_mlops_regression.pdf) — Д. С. Григорьев, [лицензия](LICENSE). Код, анализ и оформление подготовлены с помощью OpenAI Codex.
