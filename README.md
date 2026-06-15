# 스토리 설정 추출 및 Neo4j 적재 파이프라인 (ai-assistant)

이 시스템은 초기 원고 및 스토리 설정 파일(`.docx`)로부터 인물, 세력, 복선, 시대상, 장소, 사건, 아이템 및 이들의 유기적인 관계를 추출하고, 이를 로컬 **Neo4j 그래프 데이터베이스**에 구조화된 데이터로 자동 적재하는 파이프라인 프로젝트입니다.

본 파이프라인은 **LangGraph**를 활용하여 상태 기반(Stateful) 워크플로우로 설계되었으며, **LangChain** 및 **LangSmith**와 연동하여 분석 과정을 실시간 시각화 및 모니터링할 수 있습니다.

---

## 1. 시스템 아키텍처 (LangGraph 워크플로우)

본 시스템은 **LangGraph**의 StateGraph를 기반으로 아래와 같은 노드 단계를 거쳐 상태(State)를 공유하며 그래프를 생성합니다.

```
[START]
   │
   ▼
[extract_text] (1. .docx 문서 본문 및 테이블 텍스트 추출)
   │
   ▼
[chunk_text] (2. 설정 파일 기준 토큰 단위 오버랩 청크 분할)
   │
   ▼
[extract_graph] (3. Claude 3.5 모델 API 호출 및 개체/관계 추출) ◄── [로컬 캐시 레이어 적용]
   │
   ▼
[load_to_neo4j] (4. Cypher MERGE를 이용한 Neo4j 그래프 데이터 적재)
   │
   ▼
[END]
```

---

## 2. 파일 구조

*   `input/`: 분석할 스토리 설정 문서(`.docx` 파일)를 배치하는 폴더입니다.
    *   현재 `초기 설정.docx` 파일이 포함되어 있습니다.
*   `working_directory/`:
    *   `settings.yaml`: LLM 모델 설정, 청크 분할 설정 및 데이터 저장소 설정을 포함하는 메인 설정 파일입니다.
    *   `prompts/`:
        *   `extract_graph.txt`: 인물, 복선, 시대상 등의 커스텀 개체를 추출하기 위한 상세 LLM 지침 프롬프트 파일입니다.
        *   `summarize_descriptions.txt`: 식별된 엔티티 및 관계에 대한 요약 설명을 생성할 때 사용하는 프롬프트 파일입니다.
*   `docker-compose.yml`: 로컬 Neo4j 데이터베이스 서버를 구동하기 위한 Docker Compose 파일입니다.
*   `.env` / `.env.example`: API 키 및 Neo4j 접속 자격 증명, LangSmith 연동 설정을 관리하는 파일입니다.
*   `pyproject.toml` / `.python-version`: `uv`를 통해 관리되는 파이썬 가상환경 및 의존성 설정 파일입니다.
*   `run_pipeline.py`: 문서를 분석하고 LangGraph를 통해 Neo4j에 그래프를 빌드하는 파이프라인 실행 스크립트입니다.

---

## 3. 데이터베이스 및 도커 설정 (Neo4j 확인 방법)

이 프로젝트는 Neo4j 컨테이너를 가동하여 로컬 환경에서 지식 그래프를 쉽게 확인하고 시각화할 수 있도록 지원합니다.

### ① Neo4j 컨테이너 구동
터미널에서 아래 명령을 실행하여 백그라운드에서 Neo4j 서버를 실행합니다:
```bash
docker compose up -d
```

*   **포트 바인딩**:
    *   `7474`: 웹 콘솔 접속 포트 (HTTP)
    *   `7687`: 볼트 프로토콜 포트 (Python 및 VSCode 클라이언트 연결용)

### ② 웹 브라우저에서 시각화 확인
Neo4j가 구동되면 웹 브라우저를 열고 다음 주소로 이동합니다:
*   **주소**: [http://localhost:7474](http://localhost:7474)
*   **접속 정보**:
    *   **접속 방식 (Connect using)**: `bolt://localhost:7687`
    *   **사용자명 (Username)**: `neo4j`
    *   **비밀번호 (Password)**: `test1234` (docker-compose.yml에 지정된 비밀번호)
*   접속 후 상단 쿼리 창에 아래의 Cypher 쿼리를 실행하면 데이터베이스에 저장된 지식 그래프 구조를 시각화하여 확인해 볼 수 있습니다:
    ```cypher
    MATCH (n) RETURN n LIMIT 100
    ```

---

## 4. VSCode에서 Neo4j 연결 및 확인 방법

VSCode 내부에서 별도의 웹 브라우저 이동 없이 직접 데이터베이스에 쿼리를 실행하고 결과를 확인할 수 있습니다.

### ① 추천 확장 프로그램 설치
1. VSCode 마켓플레이스(좌측 보라색 블록 모양 아이콘)를 엽니다.
2. `Neo4j` 또는 `Database Client`를 검색하여 설치합니다.
    *   **추천**: **Neo4j Graph Database** (공식 지원 확장) 또는 **Database Client** (폭넓은 데이터베이스 관리 툴)

### ② 연결 설정 방법
확장 프로그램의 새 연결(New Connection) 생성 창에서 다음과 같이 값을 입력합니다:
*   **Connection Type (또는 Driver)**: `Neo4j` / `Bolt`
*   **Host**: `localhost` (또는 `127.0.0.1`)
*   **Port**: `7687`
*   **Username**: `neo4j`
*   **Password**: `test1234`
*   **Database (선택사항)**: `neo4j` (기본값)

연결에 성공하면 VSCode 사이드바에서 데이터베이스 내 스키마, 노드 레이블, 관계 유형 목록을 바로 확인할 수 있으며, Cypher 편집기(.cypher 파일)를 열어 즉시 쿼리를 수행할 수 있습니다.

---

## 5. API 비용 절약 및 캐싱 (Caching)

LLM API(Claude) 호출은 비용이 청구되는 유료 서비스이므로, 코드를 실행할 때마다 요금이 중복으로 나가는 것을 방지해야 합니다. 
이를 위해 본 프로젝트는 **로컬 파일 기반 캐싱 메커니즘**을 구현하고 있습니다.

*   **동작 원리**: 
    1. 각 텍스트 청크를 해시값(ID)으로 변환합니다.
    2. API를 호출하기 전에 `cache/` 디렉토리에 동일한 해시값의 결과 파일(JSON)이 존재하는지 확인합니다.
    3. 이미 호출된 적이 있는 청크라면 API 호출을 생략하고 로컬 캐시 파일을 읽어와 사용합니다.
    4. 새로운 청크만 Claude API를 호출하여 캐시로 저장합니다.
*   이 방식 덕분에 문서가 수정되거나 추가된 부분 외에는 **재실행 시 비용이 0원**에 수렴하게 됩니다.

---

## 6. 모니터링 및 시각화 (LangGraph & LangSmith)

파이프라인의 실행 단계를 제어하고 실시간 동작 상태를 추적하기 위해 LangGraph와 LangSmith를 활용합니다.

### ① 사용 요금 안내
*   **LangGraph**: 오픈소스 파이썬 라이브러리(`langgraph`)이므로 로컬 연동 및 개발은 **100% 무료**입니다.
*   **LangSmith**: LLM 트레이싱 및 프롬프트 모니터링을 제공하는 플랫폼으로, 개인 개발자를 위한 **무료 티어(Developer Plan)에서 매월 5,000회(Trace)까지 무료**로 이용 가능합니다.

### ② LangSmith 연동 및 설정 방법
1. [LangSmith 공식 홈페이지](https://smith.langchain.com/)에 가입합니다.
2. 계정 설정에서 API Key를 생성합니다.
3. 프로젝트 루트의 `.env` 파일에 아래 환경 변수를 추가합니다:
   ```env
   LANGCHAIN_TRACING_V2=true
   LANGCHAIN_API_KEY=발급받은_랑스미스_API_키
   LANGCHAIN_PROJECT=ai-assistant-pipeline
   
   # 계정이 속한 리전에 따라 아래의 적절한 주소를 입력합니다:
   # 유럽(EU) 리전: https://eu.api.smith.langchain.com
   # 미국/글로벌 리전: https://api.smith.langchain.com
   LANGCHAIN_ENDPOINT=https://eu.api.smith.langchain.com
   ```
4. 이후 파이프라인이 실행될 때 호출 이력, 입력 프롬프트 내용, 응답 데이터 흐름이 실시간으로 LangSmith 대시보드에 기록되며, LangGraph 노드 실행 단계가 시각적으로 연결되어 표시됩니다.

### ③ 라이브러리 설치
LangGraph 및 LangSmith 관련 기능을 사용하려면 아래 패키지를 추가해야 합니다:
```bash
uv add langgraph langsmith langchain-anthropic
```

---

## 7. 파이프라인 실행 설정 (실행 방법)

### ① 의존성 패키지 동기화
```bash
uv sync
```

### ② 파이프라인 실행
```bash
uv run run_pipeline.py
```
