# Модели схем Fabbit

Для системного прогона нужны Python 3, ngspice и нативные XML-нетлисты
Mainboard, Analog и Kelvin. Из корня репозитория:

```sh
python3 hardware/models/run.py --main build/native/main.xml \
  --analog build/native/analog.xml --dmm-expansion build/native/kelvin.xml \
  --out build/schematic-review
```

Скрипт `hardware/models/export_native.py` экспортирует эти нетлисты
через KiCad MCP Pro. Запустите его с `--launcher` и `--out build/native`
из окружения с Python-пакетом `mcp`.

`summary.json` содержит хеши входных нетлистов, результаты совместных
проверок и счётчики PASS, OPEN и FAIL. OPEN обозначает сценарий с
неподтверждёнными параметрами или ограничением модели.
