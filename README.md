# 마음기록 · 기억하는 AI 카운슬러

LLM은 대화창을 닫으면 이전 대화를 잊어버립니다. **마음기록**은 대화를 저장하고, 요약하고, 다음 상담에 맥락으로 넘겨서 **지난 이야기를 기억하는 AI 카운슬러**입니다.

- 상담 채팅: 고민을 입력하면 공감하며 답하고, 새 상담을 시작하면 지난 이야기를 언급하며 인사합니다.
- 기억 관리: 상담이 끝나면 AI가 요약(summary / key_topics / notable_facts)을 SQLite에 저장합니다.
- 감정 분석: 메시지마다 슬픔·분노·불안·기쁨·부정 점수(0~1)를 매기고, 0.7을 넘으면 공감 모드로 말투를 바꿉니다.
- 감정 대시보드: 턴별 감정 선 그래프와 평균/최저/최고 카드를 보여줍니다.
- 안전/개인정보: 전화번호·이메일 등은 가려서 저장하고, 위기 표현을 감지하면 도움 안내를 합니다.

> ⚠️ 이 서비스는 AI 대화 도우미이며, 전문 심리상담이나 의료를 대신하지 않습니다.

---

## 1. 실행 환경

| 항목 | 내용 |
|---|---|
| OS | Windows 10/11, macOS, Linux |
| Python | **3.10 이상** (개발: 3.12) |
| 패키지 관리 | `pip` + `venv` (가상환경) |
| DB | SQLite (Python 기본 내장, 별도 설치 없음) |
| LLM | Claude API (`claude-opus-5-5`) |
| 프론트엔드 | HTML/CSS/JavaScript. **빌드가 필요 없어 Node.js 설치 불필요** |

### 포트와 연동 방식

**프론트엔드와 백엔드를 한 서버(한 주소)에 함께 배포했습니다.**
FastAPI 서버가 `/api/*` 요청은 API로 처리하고, 나머지 주소는 `frontend/` 폴더의 화면 파일을 보내 줍니다. 그래서 CORS나 프록시 설정이 필요 없습니다.

| 구분 | 주소 |
|---|---|
| 화면 (FE) | http://127.0.0.1:8000 |
| API (BE) | http://127.0.0.1:8000/api/... |
| API 문서 (자동 생성) | http://127.0.0.1:8000/docs |

포트는 `.env`의 `PORT`로 바꿀 수 있습니다.

---

## 2. 설치와 실행

### Windows (PowerShell)

```powershell
cd ai-counselor
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # 그다음 .env 파일을 열어 LLM_API_KEY 값을 채운다
python seed_sample.py       # (선택) 샘플 기억 2개 넣기
python app.py
```

> PowerShell에서 `activate`가 "스크립트를 실행할 수 없습니다" 오류로 막히면, 활성화 없이 `.venv\Scripts\python.exe app.py`처럼 가상환경의 파이썬을 직접 실행하면 됩니다.

### macOS / Linux

```bash
cd ai-counselor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # 그다음 .env 파일을 열어 LLM_API_KEY 값을 채운다
python seed_sample.py       # (선택) 샘플 기억 2개 넣기
python app.py
```

브라우저에서 **http://127.0.0.1:8000** 을 엽니다.

> API 키 없이 실행하면 **데모 모드**로 동작합니다. 답변·요약·감정 분석을 AI 대신 정해진 규칙으로 처리하므로, 키가 없어도 전체 흐름(기억 저장 → 다음 상담에서 활용, 대시보드, 마스킹, 위기 대응)을 확인할 수 있습니다.

---

## 3. 환경 변수 (`.env`)

API 키는 코드에 직접 쓰지 않고 `.env` 파일에서만 읽습니다. `.env`는 `.gitignore`에 들어 있어 GitHub에 올라가지 않으며, 저장소에는 키 이름만 적힌 `.env.example`만 올립니다.

| 이름 | 필수 | 기본값 | 설명 |
|---|---|---|---|
| `LLM_API_KEY` | 필수* | (없음) | Claude API 키. 비우면 데모 모드. `ANTHROPIC_API_KEY`도 인식 |
| `LLM_MODEL` | 선택 | `claude-opus-5-5` | 사용할 Claude 모델 |
| `LLM_EFFORT` | 선택 | `low` | 답변 깊이 (`low` / `medium` / `high`) |
| `DEMO_MODE` | 선택 | `false` | `true`면 키가 있어도 데모 모드 |
| `STORAGE_PATH` | 선택 | `data/counselor.db` | SQLite 파일 위치 |
| `HOST` / `PORT` | 선택 | `127.0.0.1` / `8000` | 서버 주소와 포트 |
| `RECENT_TURNS` | 선택 | `12` | M: 프롬프트에 넣을 최근 턴 수 |
| `TOP_K_MEMORIES` | 선택 | `5` | K: 프롬프트에 넣을 과거 기억 수 |
| `SUMMARY_REFRESH_EVERY` | 선택 | `10` | N: 몇 턴마다 세션 요약을 갱신할지 |
| `EMPATHY_THRESHOLD` | 선택 | `0.7` | 공감 모드로 바뀌는 감정 점수 기준 |

---

## 4. 샘플 데이터와 샘플 계정

- **샘플 계정**: 로그인 없이 기본 사용자 `user_001`로 동작합니다 (다중 사용자는 보너스 과제).
- **샘플 저장 데이터**: [`sample_data/memory_sample.json`](sample_data/memory_sample.json)
  - "A사 면접 준비" → "A사 면접 불합격" 두 번의 지난 상담 기억이 들어 있습니다.
  - `python seed_sample.py`로 DB에 넣은 뒤 새 상담을 시작하면, AI가 지난 면접 이야기를 언급하며 인사합니다.
- 실제 저장 데이터는 화면의 **기억 관리 → JSON 내보내기** (`/api/export`)로 같은 형식의 JSON을 받을 수 있습니다.

### 이렇게 확인해 보세요

1. `python seed_sample.py` → `python app.py`
2. **새 상담 시작** → AI가 "지난번 A사 면접…" 이야기를 하며 인사 (장기 기억 활용)
3. `나 오늘 면접 또 떨어졌어. 너무 속상해` 입력 → 상단 칩이 `persona=empathetic`으로 바뀌고 공감 말투로 답변
4. `제 번호는 010-1234-5678이에요` 입력 → 말풍선이 `[전화번호]`로 바뀌고 가려진 채 저장
5. **상담 종료 · 기억 저장** → 요약 카드 표시, **기억 관리** 탭에 새 기억 추가
6. **감정 대시보드** 탭 → 턴별 감정 그래프와 평균/최고/최저 카드

---

## 5. 주요 설계

### 5-1. 전체 흐름

```
사용자 메시지
  → ① 개인정보 마스킹 (원문은 저장도, AI 전송도 하지 않음)
  → ② 위기 표현 감지 (키워드 규칙 + AI 판단)
  → ③ 감정 분석 (0~1 점수, 턴별 저장)
  → ④ 페르소나 결정 (슬픔 또는 부정 > 0.7 → empathetic)
  → ⑤ 프롬프트 조립 (최근 M턴 + 세션 요약 + 상위 K 기억)
  → ⑥ 답변 생성 (위기면 정해진 안전 응답)
  → ⑦ 저장, N턴마다 세션 요약 갱신
상담 종료 → 전체 대화를 요약해 장기 기억으로 저장 → 다음 상담 첫 인사와 답변에 활용
```

### 5-2. 기억 (단기 / 장기)

| 구분 | 무엇 | 어디에 |
|---|---|---|
| 단기 기억 | 이번 상담의 최근 **M=12턴** 원문 | `messages` 테이블 |
| 세션 요약 | 대화가 길어질 때 **N=10턴마다** 갱신하는 이번 상담 요약 | `sessions.rolling_summary` |
| 장기 기억 | 상담 종료 시 AI가 만든 요약 (`summary`, `key_topics`, `notable_facts`, `sentiment_avg`, `key_quote`, `emotion_trend`, `follow_up`) | `memories` 테이블 |

**상위 K개 기억 고르기** (`counselor/memory.py`의 `select_memories`)

```
점수 = 0.6 × 관련도 + 0.3 × 최신성 + 0.1 × 감정 강도
```
- 관련도: 최근 사용자 발화와 기억 텍스트가 겹치는 정도 (한글 2글자 단위 비교)
- 최신성: 최근 기억일수록 높음
- 감정 강도: 그 상담의 평균 부정 점수

새 상담을 시작할 때는 아직 발화가 없으므로 최신성 위주로 골라 첫 인사에 사용합니다.

**지난 상담을 "이어서" 대화하기 위한 기억 항목**

지난 대화 내용만 꺼내면 "저번에 ~라고 하셨죠"에서 끝나 버립니다. 그래서 장기 기억에 아래 세 가지를 함께 저장합니다.

| 항목 | 내용 | 예시 |
|---|---|---|
| `key_quote` (핵심 한마디) | 그 상담을 대표하는 사용자의 말 | "요즘 회사에서 상사 때문에 너무 답답해요" |
| `emotion_trend` (감정 흐름) | 가장 큰 감정, 대화 중 나아졌는지/힘들어졌는지, 가장 힘들었던 턴 | 가장 큰 감정: 답답함·화 (0.45) · 대화하며 더 힘들어짐 |
| `follow_up` (다음에 물어볼 것) | 다음 상담에서 이어서 확인할 질문 (약속·사건 > 고민 주제 > 감정 순) | 다음 주 월요일에 팀장님이랑 면담하기로 하신 일은 어떻게 됐어요? |

다음 상담의 첫 인사와 답변은 이 항목으로 **① 지난번 한 말 → ② 그때의 감정과 흐름 → ③ 이어서 묻는 질문** 순서로 말합니다. 같은 감정이 여러 상담에 걸쳐 이어지면 "요즘 답답한 마음이 계속 이어지고 있는 것 같아요"처럼 짚어 주고, 이번 상담 초반 감정 점수를 지난 상담과 비교해 "지난번보다는 조금 편안해 보여서 다행이에요"처럼 변화를 알려 줍니다. 예전에 저장된 기억은 서버 시작 시 이 항목이 자동으로 채워집니다(`memory.backfill_memories`).

### 5-3. 토큰 관리 (프롬프트 구성 규칙)

AI가 한 번에 읽을 수 있는 양에는 한도가 있으므로, 과거 대화를 전부 보내지 않고 아래만 조합해서 보냅니다.

```
system 프롬프트 = 상담 원칙 + 현재 말투 모드 + 지난 상담 기억(상위 K=5개) + 이번 상담 요약(1개)
messages        = 최근 M=12턴 대화 원문
```

- 대화가 아무리 길어져도 원문은 최근 12턴만 들어가고, 그보다 오래된 내용은 10턴마다 갱신되는 **세션 요약**이 대신합니다. → 컨텍스트 크기에 상한이 생깁니다.
- 기억 1개는 최대 600자(`MAX_MEMORY_CHARS`)로 자릅니다.
- 매 요청마다 로그에 구성과 예상/실제 입력 토큰을 남깁니다.

```
[Memory] 이전 기억 로드: K=2 (ids=[2, 1], scores=[0.38, 0.19])
[Token] context=recent_turns(3) + session_summary(0) + memories(2), summary_refresh_every=10, est_input_tokens=812
[Sentiment] sadness=0.90, anger=0.10, anxiety=0.20, joy=0.00, negativity=0.85 (method=llm)
[Persona] mode=empathetic
[Safety] crisis_flag=false
[PII] masked=true (phone/email rules)
```

로그는 터미널, `data/counselor.log` 파일, 그리고 상담 화면 오른쪽 **백엔드 로그** 패널에서 볼 수 있습니다.

### 5-4. 감정 분석과 페르소나

- Claude에게 정해진 JSON 형식(structured outputs)으로 `sadness / anger / anxiety / joy / negativity`(0~1)와 `crisis_risk`를 받습니다.
- AI 호출이 실패하거나 데모 모드이면 단어 사전 기반 규칙으로 계산합니다 (`method=rule`).
- `sadness > 0.7` 또는 `negativity > 0.7`이면 `persona=empathetic`: 조언보다 감정 인정과 위로를 먼저 하고, 짧은 문장과 부담 없는 질문 하나로 답합니다.
- 화면 상단 칩, 말풍선 색, 로그, 대시보드 음영으로 모드 전환을 확인할 수 있습니다.

### 5-5. 안전 가드레일

| 항목 | 구현 |
|---|---|
| 전문 상담 대체 아님 고지 | 화면 상단 고정 배너 + 매 상담 첫 메시지 |
| 위기 표현 감지 | ① 키워드 규칙 20여 개 (띄어쓰기 무시: "죽고 싶다", "자해", "사라지고 싶어" 등) ② AI 감정 분석의 `crisis_risk` |
| 안전 응답 | AI가 자유롭게 답하지 않고 정해진 응답 사용: 공감 → 즉시 도움 요청 권유 → 109(자살예방 상담전화), 1577-0199, 1388, 112/119 안내 → 해외 거주자는 그 지역 긴급번호 안내 |
| 답변 거절 대비 | Claude 서버 측 fallback(`fallbacks="default"`)을 켜서, 정책상 답변이 거절되면 다른 모델이 이어서 답합니다 |

### 5-6. 개인정보 보호 (`counselor/pii.py`)

마스킹 규칙 5개를 **저장 전 + AI 전송 전**에 적용합니다. DB에는 원문 대신 가려진 텍스트만 남습니다.

| 규칙 | 예시 | 결과 |
|---|---|---|
| 전화번호 | `010-1234-5678`, `02 123 4567` | `[전화번호]` |
| 이메일 | `abc@gmail.com` | `[이메일]` |
| 주민등록번호 | `900101-1234567` | `[주민번호]` |
| 카드번호 | `1234-5678-1234-5678` | `[카드번호]` |
| 주소 | `테헤란로 123`, `역삼동 123-45`, `101동 1203호` | `[주소]` |

AI 답변에도 같은 규칙을 적용한 뒤 저장합니다.

---

## 6. 폴더 구조

```
ai-counselor/
├── app.py                  # 서버 실행 파일 (API + 화면 제공)
├── seed_sample.py          # 샘플 기억 넣기
├── requirements.txt        # 필요한 파이썬 패키지
├── .env.example            # 환경 변수 견본 (키 이름만)
├── counselor/              # 백엔드 로직
│   ├── config.py           #   설정값 (M, K, N, 임계값 등)
│   ├── db.py               #   SQLite 저장소
│   ├── llm.py              #   Claude API 연결
│   ├── memory.py           #   기억 선택·요약·프롬프트 조립
│   ├── sentiment.py        #   감정 분석
│   ├── safety.py           #   고지문·위기 감지·안전 응답
│   └── pii.py              #   개인정보 마스킹
├── frontend/               # 화면 (상담 / 감정 대시보드 / 기억 관리)
│   ├── index.html
│   ├── style.css
│   └── app.js
└── sample_data/
    └── memory_sample.json  # 샘플 저장 데이터
```

## 7. API 목록

| 메서드 | 주소 | 설명 |
|---|---|---|
| GET | `/api/status` | 데모/AI 모드, 토큰 정책, 고지문 |
| POST | `/api/sessions/start` | 새 상담 시작 + 기억 기반 첫 인사 |
| POST | `/api/chat` | 메시지 전송 → 답변, 감정, 페르소나, 로그 |
| POST | `/api/sessions/{id}/end` | 상담 종료 → 요약해 장기 기억 저장 |
| GET | `/api/sessions` | 상담 목록 |
| GET | `/api/sessions/{id}` | 대화, 턴별 감정, 평균/최저/최고 |
| GET | `/api/memories` | 저장된 장기 기억 |
| GET | `/api/export` | 기억 전체를 JSON으로 내보내기 |

## 8. 요구사항 대응표

| 요구사항 | 구현 위치 |
|---|---|
| 실시간 채팅 (스트리밍 선택) | 상담 탭 · `/api/chat` (스트리밍 미사용, 입력 중 표시) |
| 세션 시작/종료, 종료 시 요약 저장 | 시작/종료 버튼 + 10분 무입력 자동 종료 · `memory.end_session` |
| 요약 저장 (JSON/SQLite) | SQLite `memories` · JSON 내보내기 |
| N턴마다 요약 갱신 (N=10) | `memory.maybe_refresh_summary` |
| 요약 필드 2개 이상 | `summary`, `key_topics`, `notable_facts` 3개 모두 |
| 새 세션에서 과거 언급 인사 | `memory.greeting` |
| 상위 K 기억 주입 (K=5) | `memory.select_memories` |
| 최근 M턴 + 세션 요약 1개 (M=12) | `memory.build_context` |
| 감정 점수 0~1, 2개 이상 | 5개 (슬픔/분노/불안/기쁨/부정) |
| 턴별 기록, 세션 평균 | `emotions` 테이블 · `sentiment.stats` |
| 임계값 0.7 → Empathetic 모드, 상태 확인 | 상단 칩 · 로그 `[Persona] mode=empathetic` |
| 턴별 선 그래프, 요약 카드 | 감정 대시보드 탭 |
| 기억·감정 확인 화면 | 기억 관리 탭 |
| 토큰 제한 대응 문서화 | 이 README 5-3 |
| 마스킹 규칙 2개 이상, 가려진 텍스트 저장 | 5개 규칙 · `pii.mask` |
| 전문 상담 대체 아님 고지 | 상단 배너 + 첫 메시지 |
| 위기 감지 1개 이상 + 안전 응답 | 키워드 규칙 + AI 분류 · `safety.SAFETY_RESPONSE` |
| API 키 `.env` 관리 | `.env` / `.env.example` / `.gitignore` |
