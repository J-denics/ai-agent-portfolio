# 장마감 — 국내 주식 리서치 Agent 실행 코드

[프로젝트 설명](../../projects/korean-stock-ai.md) · [평가 근거](../../projects/stock-evidence.md) · [파일 목록과 SHA-256](SOURCE_MANIFEST.json)

2026-12-07 로컬 `korean-stock-ai`에서 대화형 앱과 기존 테스트를 선별한 소스 묶음입니다. 선별한 원본 57개 중 3개 모듈을 공개본에서 수정하고, 요청 지표 처리 모듈과 회귀 테스트 파일을 추가해 총 59개 소스·테스트·평가 파일을 제공합니다. 원래 개발 프로젝트는 변경하지 않았으며 manifest에 원본·현재 해시를 구분했습니다. 이 README와 평가 안내는 공개용으로 작성했습니다.

## 준비 환경

- 원본 프로젝트 기준 Python 3.10 이상. 이번 회귀 검사는 Windows / Python 3.13.17에서 실행했습니다.
- 앱은 Python 표준 라이브러리를 사용합니다. 별도 pip 패키지 설치가 필요하지 않습니다.
- 실제 대화에는 로컬 Ollama 서버와 `qwen2.5:7b` 모델이 필요합니다. 기존 개발 환경은 8GB NVIDIA GPU였으며 메모리 요구량은 대화 길이와 모델에 따라 달라집니다.
- 시세·공시·재무 조회에는 인터넷 연결이 필요합니다. 공시·재무 기능에는 사용자가 발급한 OpenDART 인증키가 필요합니다.

## 실행

포트폴리오 저장소 최상위에서 PowerShell로 실행합니다.

```powershell
cd code/korean-stock-agent

# Ollama 설치 후 최초 모델 준비
ollama pull qwen2.5:7b

# Ollama가 127.0.0.1:11434에서 실행 중인 상태에서 앱 실행
python -X utf8 server.py --port 8765
```

Ollama가 실행 중이 아니라면 별도 터미널에서 `ollama serve`로 시작합니다. 앱은 [http://127.0.0.1:8765](http://127.0.0.1:8765)에서 열며 터미널의 Ctrl+C로 종료합니다. 동일 포트에 다른 앱이 실행 중이면 `--port` 값을 바꿉니다.

기본 모델은 `qwen2.5:7b`입니다. 다른 로컬 모델을 사용할 때는 실행 전에 `STOCK_AI_MODEL` 환경변수를 설정할 수 있지만, 모델별 답변 품질은 별도 평가가 필요합니다.

### OpenDART 연결

앱의 DART 설정 화면에서 본인의 인증키를 입력합니다. 키는 서버 실행 중 메모리에 보관됩니다. `DART_API_KEY` 프로세스 환경변수도 지원합니다. `.env` 파일을 자동으로 읽는 기능은 없습니다.

키가 없으면 공시·재무 조회가 제한되며, 자료를 얻지 못한 상태를 표시합니다. 키 없이 가능한 시세 조회도 제공처의 응답 상태에 영향을 받습니다.

## 코드를 읽는 순서

| 관심 영역 | 진입점 |
| --- | --- |
| 요청 처리·로컬 웹 서버 | [server.py](server.py) |
| 대화 상태·계획·설명 생성 | [dialogue.py](dialogue.py)의 `ConversationStore`, `ResearchAgent` |
| 도구 스키마·인자 검증 | [agent_tools.py](agent_tools.py)의 `tool_schemas`, `ToolService` |
| 오류별 복구·종료 | [recovery.py](recovery.py)의 `Recovery`, [network_budget.py](network_budget.py) |
| 요청·근거·답변 검사 | [request_contract.py](request_contract.py), [evidence_contract.py](evidence_contract.py), [answer_contract.py](answer_contract.py) |
| 명시한 시장 지표·조회 범위와 회귀 검사 | [market_request.py](market_request.py), [test_market_request_regressions.py](tests/test_market_request_regressions.py) |
| 후속 질문 회귀 검사 | [test_dialogue_followup_regressions.py](tests/test_dialogue_followup_regressions.py) |
| 화면 | [web/index.html](web/index.html), [web/app.js](web/app.js), [web/style.css](web/style.css) |

## 기존 테스트 실행

이 폴더에서 실행합니다. 테스트는 외부 조회와 모델 응답을 모의하며 일부 검사는 로컬 HTTP 서버를 열어 요청합니다.

```powershell
python -X utf8 -B -m unittest discover -s tests
```

2026-12-07 검사 결과는 **471개 통과, 실패·오류·건너뜀 0개** (기존 462개 + 추가 9개)입니다. 실제 Ollama 추론과 외부 API 연동을 새로 실행한 결과는 아닙니다. [검증 기록](../../projects/evidence/stock-publication-check.json)

대화 평가 도구의 사용 범위와 실행 예시는 [evaluation/README.md](evaluation/README.md)에 정리했습니다.

## 실제 실행 확인

2026-12-07 수정 전 5턴과 브라우저 입력에서 RSI 누락·조회 범위 확대·거래량 설명 문제를 확인했습니다. 공개본 수정 후 실제 `qwen2.5:7b`와 시세로 4턴을 재검증해 요청 지표·기준일·회사 전환·가격 조회 범위를 확인했습니다. 거래량 설명은 모델 검증 실패 후 조회값 기반 대체 설명을 사용했습니다. DART 정상 조회 검증은 보류했습니다. [수정 전후 결과](../../projects/stock-live-check.md)

2026-12-08 브라우저 입력으로 RSI와 거래량 후속 질문을 추가 확인했습니다. [수정 후 시연 화면](../../assets/README.md)

## 데이터와 공개 범위

실행 중 수정 피드백은 `data/feedback.sqlite3`에 저장될 수 있습니다. 일반 대화 상태는 서버 메모리에 유지합니다. 데이터 경로는 `STOCK_AI_DATA_DIR` 환경변수로 바꿀 수 있습니다.

수집 DB, 사용자 피드백, 실행 로그, 모델 가중치, 원본 대화 기록, API 키는 포함하지 않았습니다. 별도 예측 모델의 `quant/` 및 수집·학습 환경도 제외했습니다. 해당 실험의 결과는 [모델 비교 근거](../../projects/stock-evidence.md)에서 확인할 수 있습니다.

과거 개발용 13/13턴 결과는 당시 코드의 기록이며 이번 공개본과 버전이 다릅니다. 이번 471개 회귀 검사와 구분해 해석해야 합니다.
