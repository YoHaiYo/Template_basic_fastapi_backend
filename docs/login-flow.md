# 로그인할 때 일어나는 일

`POST /v1/auth/token` 요청 하나가 서버 안에서 어떤 단계를 거쳐 **Access 토큰 + Refresh 토큰**이 되어 돌아오는지 순서대로 따라갑니다.

## 한눈에 보기

```mermaid
sequenceDiagram
    autonumber
    participant C as 클라이언트
    participant M as 미들웨어
    participant R as 라우터 /v1/auth/token
    participant S as 서비스 signin_user
    participant DB as PostgreSQL
    participant RD as Redis

    C->>M: POST /v1/auth/token<br/>form: username=email, password
    M->>R: 통과 (CORS, 호스트, 본문 크기 확인)
    R->>RD: INCRBY ratelimit:global:IP 1 (120/분)
    R->>RD: INCRBY ratelimit:/auth/token:IP 1 (10/분)
    R->>R: form → UserSignInData 검증 (이메일 형식, 비밀번호 8~50자)
    R->>S: signin_user(email, password)
    S->>DB: SELECT user WHERE lower(email) = ?
    DB-->>S: user 또는 없음
    S->>S: bcrypt로 비밀번호 비교
    S->>RD: GET token-version-email
    RD-->>S: 버전 (없으면 0)
    S->>S: JWT 2개 서명 (JWT_SECRET)
    S-->>R: Token
    R-->>M: 200 JSON
    M-->>C: 200 + 보안 헤더, 요청 로그 기록
```

요청 하나가 **Redis 명령 3~5개**(카운터 2개, 첫 요청이면 만료 설정 2개, 버전 조회 1개)와 **DB 쿼리 1개**를 씁니다. 로컬에서 재보면 로그인 한 번에 약 0.2초가 걸리는데, 대부분은 일부러 느리게 만든 비밀번호 비교(bcrypt) 시간입니다.

---

## 1. 클라이언트가 보내는 요청

로그인은 JSON이 아니라 **form 형식**입니다. OAuth2 표준(password grant)을 따르기 때문에 이메일을 `username`이라는 이름으로 보냅니다.

```http
POST /v1/auth/token
Content-Type: application/x-www-form-urlencoded

username=test@example.com&password=password123
```

```bash
curl -X POST http://localhost:8000/v1/auth/token \
  -d "username=test@example.com" -d "password=password123"
```

Swagger(`/docs`)의 **Authorize 🔒** 버튼도 이 형식으로 이 엔드포인트를 호출합니다. `tokenUrl="v1/auth/token"` 설정이 그 연결고리입니다 ([services/auth.py](../app/services/auth.py)의 `oauth2_scheme`).

## 2. 미들웨어 통과

라우터에 닿기 전에 [main.py](../app/main.py)에 등록된 미들웨어를 바깥쪽부터 차례로 지납니다. `add_middleware`는 **나중에 등록한 것이 바깥쪽**이라, 코드에 적힌 순서와 반대로 실행됩니다.

```mermaid
flowchart LR
    A[요청] --> L[요청 로그] --> B[본문 크기<br/>1MB 초과 → 413] --> H[보안 헤더] --> D[docs 차단] --> T[허용 호스트<br/>아니면 400] --> G[GZip] --> C[CORS<br/>Origin 확인] --> R[라우터]
```

| 미들웨어 | 로그인에서 하는 일 |
| --- | --- |
| 요청 로그 | 응답이 나간 뒤 경로, 메서드, 상태 코드, 처리 시간을 `logs/app.log`에 기록 |
| 본문 크기 제한 | `Content-Length`가 1MB를 넘으면 바로 413 |
| 보안 헤더 | 응답에 `X-Content-Type-Options`, `X-Frame-Options` 등을 붙임 |
| docs 차단 | `/docs` 경로만 해당. 로그인과는 무관 |
| TrustedHost | `Host` 헤더가 `localhost`, `127.0.0.1` 등 허용 목록에 없으면 400 |
| CORS | 브라우저 요청이면 `Origin`이 `ALLOWED_ORIGINS`에 있는지 확인 |

## 3. 속도 제한 (Redis)

라우터가 함수를 실행하기 전에 의존성(`Depends`) 두 개가 먼저 돌며 Redis 카운터를 1씩 올립니다 (`INCRBY key 1`). 카운터가 처음 만들어질 때는 `EXPIRE key 60`도 함께 보냅니다.

| 순서 | 어디서 | Redis 키 | 한도 |
| --- | --- | --- | --- |
| 1 | [api_router.py](../app/api_router.py): 모든 `/v1` 요청 | `ratelimit:global:<IP>` | 120회/분 |
| 2 | [routers/auth.py](../app/routers/auth.py): 로그인 엔드포인트 | `ratelimit:/auth/token:<IP>` | 10회/분 |

카운터는 첫 요청 시점부터 60초 뒤에 사라집니다 (고정 윈도). 한도를 넘으면 함수는 실행되지도 않고 `429 Too Many Requests` + `Retry-After` 헤더가 돌아갑니다. 로그인 한도를 따로 낮게 둔 이유는 **비밀번호 무차별 대입(brute force)** 을 늦추기 위해서입니다. 구현은 [rate_limit.py](../app/rate_limit.py)에 있습니다.

## 4. 입력 검증

`OAuth2PasswordRequestForm`이 form에서 `username`, `password`를 꺼내고, 라우터의 `signin` 함수가 이를 [`UserSignInData`](../app/schemas/auth.py) 스키마로 검증합니다.

- 이메일 형식이 아니면 → **422**
- 비밀번호가 8자 미만이거나 50자 초과면 → **422**
- 통과하면 이메일을 **소문자로 변환**합니다 (`Test@Example.com` → `test@example.com`)

## 5. 사용자 찾기 + 비밀번호 확인

[`signin_user`](../app/services/auth.py) → `_authenticate_user`가 실제 인증을 합니다.

```mermaid
flowchart TD
    A[_authenticate_user] --> B{DB에 이메일이<br/>있나?}
    B -- 없음 --> C[가짜 해시로<br/>bcrypt 한 번 실행]
    C --> X[False → 401]
    B -- 있음 --> D{bcrypt.checkpw<br/>비밀번호 일치?}
    D -- 아니오 --> X
    D -- 예 --> E[user 반환]
```

**DB 조회**: `get_user`가 `lower(email)`로 비교해서 대소문자와 상관없이 찾습니다.

**비밀번호 비교**: DB에는 비밀번호 원문이 아니라 **bcrypt 해시**만 저장되어 있습니다. 입력한 비밀번호를 같은 방식으로 해싱해서 비교하므로, 서버도 원래 비밀번호를 알 수 없습니다.

**왜 사용자가 없어도 bcrypt를 돌리나?** 타이밍 공격 때문입니다.

| 처리 방식 | 없는 이메일 | 틀린 비밀번호 | 공격자가 알 수 있는 것 |
| --- | --- | --- | --- |
| 없으면 바로 401 (가정) | 수 ms | 약 0.2초 | 응답 속도로 **가입된 이메일인지** 알아냄 |
| 없어도 bcrypt 실행 (이 프로젝트, 실측) | 0.197초 | 0.197초 | 구분할 수 없음 |

그래서 파일 맨 위에 `_DUMMY_PASSWORD_HASH`라는 가짜 해시를 미리 만들어 두고, 사용자가 없을 때 이걸로 비교해서 시간을 맞춥니다. 에러 메시지도 두 경우 모두 똑같이 `Incorrect email or password`입니다.

## 6. 토큰 버전 조회 (Redis)

```python
version = await redis_manager.get_int(token_version_key(data.email))
```

Redis에서 `token-version-<email>` 값을 읽습니다. 한 번도 로그아웃하지 않은 사용자는 키가 없어서 `0`입니다. 이 숫자를 토큰 안에 `ver`로 넣어 두면, 나중에 로그아웃하거나 비밀번호를 바꿔서 버전이 올라갔을 때 **이 토큰이 옛날 토큰이라는 걸** 알아챌 수 있습니다.

## 7. JWT 두 개 만들기

`_issue_token_pair`가 `_create_token`을 두 번 호출해서 Access와 Refresh를 만듭니다. 둘 다 같은 `JWT_SECRET`으로 서명하고, `type`과 수명만 다릅니다.

```json
{
  "sub": "test@example.com",
  "ver": 0,
  "type": "access",
  "exp": 1767168900,
  "jti": "9f2c1e7a4b0d..."
}
```

| 필드 | 의미 |
| --- | --- |
| `sub` | 누구의 토큰인지 (이메일) |
| `ver` | 6단계에서 읽은 토큰 버전 |
| `type` | `access` 또는 `refresh`. 서로 바꿔 쓰지 못하게 함 |
| `exp` | 만료 시각. Access 15분, Refresh 28일 뒤 |
| `jti` | 무작위 값. 같은 사람이 같은 초에 두 번 로그인해도 토큰이 달라짐 |

```
eyJhbGciOiJIUzI1NiIs...  .  eyJzdWIiOiJ0ZXN0QGV4...  .  Xk3p9...
└──── header ─────────┘     └──── payload (위 JSON) ─┘     └ 서명 ┘
```

payload는 암호화가 아니라 **base64 인코딩**일 뿐이라 누구나 읽을 수 있습니다. 대신 서명은 `JWT_SECRET` 없이는 만들 수 없어서, 내용을 한 글자라도 바꾸면 검증에 실패합니다. 그래서 payload에는 비밀번호나 개인정보를 넣지 않습니다.

## 8. 응답

```json
{
  "token_type": "Bearer",
  "access_token": "eyJhbGciOi...",
  "refresh_token": "eyJhbGciOi...",
  "access_expires_at": "2026-12-31T07:35:00Z",
  "refresh_expires_at": "2027-01-28T07:20:00Z"
}
```

응답은 다시 미들웨어를 거꾸로 지나며 보안 헤더가 붙고, 요청 로그가 한 줄 기록됩니다.

```json
{"timestamp": "2026-12-31 17:48:27,916", "level": "INFO", "module": "middlewares", "funcName": "log_request_middleware", "lineno": 33, "message": "{'url': '/v1/auth/token', 'method': 'POST', 'status_code': 200, 'process_time': '0.23s'}"}
```

**로그인할 때 서버에 새로 저장되는 것은 없습니다.** 세션 테이블도 없고, Redis에 토큰을 저장하지도 않습니다 (속도 제한 카운터만 올라갑니다). JWT 자체가 "누구인지"를 담고 있어서 서버가 기억할 필요가 없기 때문입니다. Redis에 무언가가 저장되는 건 **토큰을 취소할 때**(로그아웃, 리프레시)뿐입니다.

---

## 실패하면 어떤 응답이 오나

| 상황 | 단계 | 상태 코드 | `detail` |
| --- | --- | --- | --- |
| 1분에 로그인 10회 초과 | 3 | 429 | `Too many requests. Please try again later.` |
| 이메일 형식 오류, 비밀번호 길이 오류 | 4 | 422 | 검증 에러 목록 |
| 없는 이메일 | 5 | 401 | `Incorrect email or password` |
| 틀린 비밀번호 | 5 | 401 | `Incorrect email or password` (위와 똑같음) |
| `Host` 헤더가 허용 목록에 없음 | 2 | 400 | JSON이 아닌 평문 `Invalid host header` |
| 브라우저 Origin이 `ALLOWED_ORIGINS`에 없음 | 2 | 브라우저가 차단 | 콘솔에 CORS 에러 |

HTTPException 응답에는 [main.py](../app/main.py)의 예외 핸들러가 `path`, `timestamp`를 덧붙입니다.

---

## 로그인 이후: 토큰 쓰기

받은 Access 토큰은 로그인 전용 API를 부를 때 `Authorization` 헤더에 넣습니다.

```mermaid
sequenceDiagram
    participant C as 클라이언트
    participant D as get_current_user
    participant RD as Redis
    participant DB as PostgreSQL

    C->>D: GET /v1/auth/me<br/>Authorization: Bearer access_token
    D->>RD: 블랙리스트에 있나? (로그아웃한 토큰)
    D->>D: 서명 + 만료 확인 (JWT_SECRET)
    D->>D: type == access ?
    D->>RD: GET token-version-email → ver 비교
    D->>DB: 사용자 조회
    D-->>C: 200 사용자 정보 (하나라도 실패하면 401)
```

라우터에 `user: CurrentUserDep`를 붙이면 이 검사가 자동으로 실행됩니다 ([dependencies.py](../app/dependencies.py)의 `get_current_user`).

Access 토큰이 15분 뒤 만료되면 Refresh 토큰으로 새 토큰 한 쌍을 받습니다.

```mermaid
sequenceDiagram
    participant C as 클라이언트
    participant A as API

    C->>A: GET /v1/auth/me (Bearer A1)
    A-->>C: 401 만료
    C->>A: POST /v1/auth/refresh_token {R1}
    Note over A: R1 블랙리스트 등록 (1회용)
    A-->>C: A2 + R2
    C->>A: GET /v1/auth/me (Bearer A2)
    A-->>C: 200
```

사용자 입장에서는 이 과정이 보이지 않습니다. 프론트엔드가 401을 받으면 자동으로 리프레시하고 원래 요청을 다시 보내기 때문입니다. 리프레시까지 실패했을 때만 로그인 화면으로 돌아갑니다.

---

## 직접 확인하기

1. 서버와 Redis 모니터를 띄웁니다.
   ```powershell
   uv run uvicorn app.main:app --reload
   memurai-cli monitor          # 다른 터미널
   ```
2. [web/index.html](../web/index.html) 플레이그라운드에서 **Log in**을 누릅니다.
3. 모니터에 이 순서로 찍히는지 봅니다.
   ```
   "INCRBY" "ratelimit:global:127.0.0.1" "1"
   "EXPIRE" "ratelimit:global:127.0.0.1" "60"        ← 카운터가 새로 생길 때만
   "INCRBY" "ratelimit:/auth/token:127.0.0.1" "1"
   "EXPIRE" "ratelimit:/auth/token:127.0.0.1" "60"   ← 카운터가 새로 생길 때만
   "GET" "token-version-test@example.com"
   ```
   1분 안에 다시 로그인하면 `EXPIRE` 없이 `INCRBY`만 찍힙니다. 비밀번호가 틀리면 `GET token-version-...`이 찍히지 않습니다 (5단계에서 멈추기 때문).
4. 플레이그라운드의 요청 기록에서 `access_token`을 복사해 [jwt.io](https://jwt.io)에 붙여 넣으면 payload를 볼 수 있습니다. 테스트용 토큰만 넣으세요.

## 관련 코드

| 단계 | 파일 | 위치 |
| --- | --- | --- |
| 엔드포인트 | [routers/auth.py](../app/routers/auth.py) | `signin` |
| 속도 제한 | [rate_limit.py](../app/rate_limit.py), [api_router.py](../app/api_router.py) | `RateLimit.__call__` |
| 입력 스키마 | [schemas/auth.py](../app/schemas/auth.py) | `UserSignInData`, `Token` |
| 인증 로직 | [services/auth.py](../app/services/auth.py) | `signin_user`, `_authenticate_user`, `_issue_token_pair`, `_create_token` |
| 토큰 검증 | [dependencies.py](../app/dependencies.py) | `get_current_user` |
| 미들웨어 | [main.py](../app/main.py), [middlewares.py](../app/middlewares.py) | `initiate_app` |
