# Проверка на GitHub Actions

|Сравнение с принятой базой|Коммит|Защищено|Потеряно|Журнал GitHub Actions|
|---|---|---:|---:|---|
|[A/A](aa.md)|a0c10f9|16|0|[PASS](https://github.com/manaer6-alt/study-intsys-labs/actions/runs/50099763449)|
|[Обрезка](candidate.md)|56788a4|16|6|[FAIL](https://github.com/manaer6-alt/study-intsys-labs/actions/runs/50100501604)|
|[Обрезка с пометкой](fourth.md)|a35f0a3|16|5|[FAIL](https://github.com/manaer6-alt/study-intsys-labs/actions/runs/50100723480)|

В обоих отклонённых выпусках проверки кода прошли. Причина отказа видна в шаге Compare three saved runs per task и отчёте gate-report. [Конфигурация](../../.github/workflows/regression.yml) читает [версию](../current.txt). Оба изменения отклонены, в основной ветке сохранена исходная конфигурация с контрольной сводкой aa. [Первые расхождения](review.md).
