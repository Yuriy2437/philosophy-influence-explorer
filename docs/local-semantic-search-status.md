# Локальный семантический поиск: состояние на 2026-12-24

## Что работает

- Neo4j 5.26.30 в контейнере `philosophy-corpus-neo4j`. Снаружи порт `7688`, внутри контейнера `7687`.
- В базе 1 387 фрагментов `Passage` (датасет `curated_corpus_v1`), все с эмбеддингами, и 14 концептов.
- Эмбеддинги: локальная Ollama, модель `bge-m3:567m`, 1024 измерения. Векторы фрагментов посчитаны в Colab (Tesla T4), без Gemini/Google. Проверка на 60 фрагментах, посчитанных в Ollama: cosine min 0.9997, mean 1.0000.
- API `POST /api/v1/passages/search` возвращает результаты; `GET /api/v1/health/database` отвечает `ok`.

## Как работает поиск

- Запрос эмбеддится в Ollama (`/api/embed`), затем Neo4j считает `vector.similarity.cosine` по всем `Passage` с подходящими `dataset`, `embedding_provider`, `embedding_model`, `embedding_dimensions`.
- Векторный индекс в поиске не используется (ретривер сканирует все узлы).

## Переменные окружения для запуска

- `NEO4J_URI=bolt://localhost:7688` (в `.env` стоит `bolt://localhost:7687`, поэтому при локальном запуске его нужно переопределять).
- `NEO4J_PASSWORD`: пароль локального контейнера, задаётся через `Read-Host`, в файлы не сохраняется.
- `NEO4J_RETRIEVAL_TRANSACTION_TIMEOUT_SECONDS=120` (по умолчанию 10).
- Из `.env`: `NEO4J_USERNAME=neo4j`, `NEO4J_DATABASE=neo4j`, `EMBEDDING_PROVIDER=ollama`, `EMBEDDING_MODEL=bge-m3:567m`, `EMBEDDING_DIMENSIONS=1024`, `EMBEDDING_TIMEOUT_SECONDS=300`, `OLLAMA_BASE_URL=http://localhost:11434`.

## Почему таймаут 120 секунд

- При значении по умолчанию (10 с) поиск возвращал 503 «Semantic search service is temporarily unavailable». Любая `Neo4jError` в ретривере превращается в `RuntimeError`, а API — в это сообщение.
- С 120 с тот же запрос проходит. Замеры на ноутбуке (Celeron N4500, 3,8 ГБ RAM): холодный первый запрос в Neo4j 8–14 с, тёплый около 0,6–2,7 с.

## Что нужно запущено

- Для поиска: Docker с контейнером Neo4j, Ollama (`ollama serve`) и `uvicorn`.
- Для запросов на чтение к базе: только Docker и Neo4j.

## Замеры времени

- Эмбеддинг запроса: холодный около 17–18 с (после 5 минут простоя Ollama), тёплый 2,5–4,0 с.
- Поиск через API: 34,5 с (холодный) и 9,8 с (тёплый).
- Узкое место, судя по замерам, холодный старт Ollama и Neo4j при малой свободной памяти. Причина по памяти не измерялась.

## Проверка качества (12 запросов, limit 5)

- Автор в топ-5: 8 из 10 запросов с ожидаемым автором; на 1-м месте в 7.
- Корпус перекошен: Кузанский 830 и Франк 550 фрагментов (почти все русские OCR), Гегель 3, Кант 2, Милль 2. Выводы по Канту, Миллю и Гегелю малонадёжны.
- Запросы про «хорошую жизнь» возвращают Франка и Кузанского.

## Граф

- 23 связи `DISCUSSES` покрывают 16 фрагментов из 1 387 (около 1,2 %); у остальных `concepts` пуст.
- Концепты привязаны к произведениям: Кузанский, Гегель, Франк, Милль, Кант.

## Известные ограничения

- Тексты получены OCR; `review_status: candidate`, `verification_status: not_checked`.
- Слабая разметка концептов; фильтр `concept_family` затрагивает единицы фрагментов.
- Нет контрольного набора запросов в репозитории (результаты в `eval-search-2026-12-24.csv`, файл локальный).

## Не проверено

- Точное имя переменной таймаута выведено из имени поля настроек; работает на практике.
- Влияние свободной памяти на холодный старт не измерялось.
- Время и качество на другом компьютере не проверялись.

## Запуск локального стенда (Windows PowerShell)

Порядок: Docker/Neo4j, затем Ollama, затем API. Все команды выполняются вручную, ничего не запускается автоматически.

1. Neo4j (если контейнер остановлен):

```powershell
docker start philosophy-corpus-neo4j
docker ps --filter "name=philosophy-corpus-neo4j"
```

2. Ollama (отдельное окно; модель `bge-m3:567m` уже скачана):

```powershell
ollama serve
```

3. API (третье окно):

```powershell
cd C:\philosophy-influence-explorer
$env:NEO4J_URI = "bolt://localhost:7688"
$env:NEO4J_PASSWORD = Read-Host "Neo4j password"
$env:NEO4J_RETRIEVAL_TRANSACTION_TIMEOUT_SECONDS = "120"
uv run uvicorn philosophy_influence_explorer.main:app
```

Флаг `--reload` лучше не добавлять: при перезагрузке модуль и клиент Neo4j создаются заново, а на этом ноутбуке памяти мало. Для разработки его можно включить.

4. Быстрая проверка (четвёртое окно):

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/database
```

Ожидаемый ответ: `status = ok`.

Если поиск отвечает 503, проверьте по порядку: запущен ли Ollama (`Invoke-RestMethod http://localhost:11434/api/tags`), переопределён ли `NEO4J_URI` на порт 7688, задан ли таймаут 120.

## Контрольные запросы

### Поиск по API (12 запросов, limit 5)

Первый запрос после простоя занимает около 35 с (холодные Ollama и Neo4j), поэтому сначала сделайте один прогревочный запрос. Скрипт сохраняет `eval-search-<дата>.csv` в текущей папке.

```powershell
cd C:\philosophy-influence-explorer
$cases = @(
  @{q="What is the categorical imperative and why should humanity be treated as an end in itself?"; exp="kant"},
  @{q="Категорический императив и человечество как цель сама по себе"; exp="kant"},
  @{q="Why should individual liberty be limited only to prevent harm to others?"; exp="mill"},
  @{q="Свобода личности и принцип вреда"; exp="mill"},
  @{q="How does pure being pass into nothing and become?"; exp="hegel"},
  @{q="Переход бытия в ничто и становление"; exp="hegel"},
  @{q="Learned ignorance and the coincidence of opposites in the infinite"; exp="cusanus"},
  @{q="Ученое незнание и совпадение противоположностей"; exp="cusanus"},
  @{q="The unknowable as the ground of reality"; exp="frank"},
  @{q="Непостижимое как первооснова бытия"; exp="frank"},
  @{q="What is the nature of the good life?"; exp=""},
  @{q="Что такое счастье и хорошая жизнь?"; exp=""}
)
$uri = "http://127.0.0.1:8000/api/v1/passages/search"
$rows = foreach ($c in $cases) {
  $body = [Text.Encoding]::UTF8.GetBytes((@{q=$c.q; limit=5} | ConvertTo-Json -Compress))
  $t = Get-Date
  try {
    $r = Invoke-RestMethod -Method Post -Uri $uri -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 300
    $works = @($r.results | ForEach-Object { $_.work_id })
    $rank = "-"
    if ($c.exp) { for ($i=0; $i -lt $works.Count; $i++) { if ($works[$i] -like "work:$($c.exp):*") { $rank = $i+1; break } } }
    [pscustomobject]@{ query=$c.q; expected=$c.exp; first_hit_rank=$rank; top1_work=$works; top1_score=[math]::Round($r.results.score,3); all_works=($works -join "; "); seconds=[math]::Round(((Get-Date)-$t).TotalSeconds,1) }[0]
  } catch {
    [pscustomobject]@{ query=$c.q; expected=$c.exp; first_hit_rank="ERR"; top1_work=""; top1_score=""; all_works=$_.Exception.Message; seconds=[math]::Round(((Get-Date)-$t).TotalSeconds,1) }
  }
}
$rows | Select-Object query,expected,first_hit_rank,top1_work,top1_score,seconds | Format-Table -AutoSize
$rows | Export-Csv -Path ".\eval-search-$(Get-Date -Format yyyy-MM-dd).csv" -NoTypeInformation -Encoding UTF8
```

Результаты прогона 2026-12-24: автор в топ-5 у 8 из 10 запросов с ожидаемым автором, на 1-м месте у 7 (Милль по-русски и Гегель по-английски не попали в топ-5). Выборка по Канту, Миллю и Гегелю слишком мала, чтобы делать выводы.

### Проверка корпуса в Neo4j (`cypher-shell`)

Распределение фрагментов по авторам и языкам (на 2026-12-24 всего 1 387; Кузанский 830, Франк 550, Гегель 3, Кант 2, Милль 2):

```cypher
MATCH (p:Passage)
RETURN split(p.work_id, ':') AS author, p.language AS language, count(*) AS n[1]
ORDER BY author, language;
```

Число фрагментов с эмбеддингами нужной модели и размерности (ожидается 1 387):

```cypher
MATCH (p:Passage)
WHERE p.embedding_model = "bge-m3:567m" AND p.embedding_dimensions = 1024
RETURN count(p) AS embedded;
```
