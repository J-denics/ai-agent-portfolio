# 정지훈 | Backend & AI Agent Engineering

Java·Spring 기반 공공 시스템에서 외부 API 연계, 배치 자동화, 대용량 데이터 처리와 서버 구축을 경험했습니다. 이 경험을 바탕으로 **도구 호출과 데이터 검증, 대화 상태와 오류 복구를 설계하는 AI Agent 개발자**로 성장하고 있습니다.

[GitHub](https://github.com/J-denics) · [백엔드 경력](career/backend.md) · [학습 기록](learning/README.md) · [전체 화면·결과 모음](assets/README.md) · [코드·근거 자료 안내](PUBLICATION.md)

## 핵심 경험

| 영역 | 경험과 결과 |
| --- | --- |
| 대용량 데이터 처리 | 5억 건 이상 누적된 Tibero 환경에서 쿼리 튜닝으로 **통계 집계 시간 30분 이상 → 3분 30초** |
| 외부 시스템 연계 | Spring 비동기 호출, 스케줄러, 예외 처리와 로깅 개선. **API 호출 실패율 3% → 0.2%** |
| 서비스 구축 | 요구사항·데이터·시험 설계, **백엔드 API 56개 개발**, WEB/WAS 구성 |
| AI 서비스 개발 | 국내 주식 리서치 Agent의 도구·대화·오류 처리, RFP 분석 서비스의 추론 최적화 |

[백엔드 사례와 성과 범위](career/backend.md)

## 주요 프로젝트

프로젝트별 소개, 실행 방법, 시연·결과 자료를 아래에서 바로 확인할 수 있습니다.

| 프로젝트 | 소개·설계 | 실행 방법 | 시연·결과 자료 |
| --- | --- | --- | --- |
| **장마감 — 주식 Agent** | [문제·역할·구조·검증 결과](projects/korean-stock-ai.md) | [모델 준비·앱 실행·테스트](code/korean-stock-agent/README.md) | [RSI·거래량 실제 시연 화면](assets/README.md#stock-agent-demo) |
| **Enterprise Work Assistant — RFP** | [문제·역할·추론 개선](projects/enterprise-work-assistant.md) | [모델 준비·앱 실행·시연 순서](projects/rfp-demo.md#실행-방법) | [실제 분석 화면 4장·결과 JSON](projects/rfp-demo.md) · [최신 검증과 한계](projects/rfp-validation.md) |

두 프로젝트 모두 실제 실행 화면을 제공합니다. RFP는 공개용 가상 문서를 사용했으며, 시연 결과와 별도의 품질 검증 결과를 구분했습니다.

### 장마감 — 국내 주식 리서치 Agent

**개인 프로젝트 · Python · Ollama / Qwen**

회사·기간·재무 기준이 바뀌는 연속 질문에 대응하고, 조회한 시세·재무·공시를 근거로 설명하는 로컬 Agent입니다.

- **역할:** AI 개발 도구와 협업해 조회 도구 연결, 대화 상태 관리, 오류 복구와 응답 검증을 구현·검토했습니다.
- **설계:** 모델은 조회 계획과 설명을 작성하고, 코드는 읽기 전용 도구 4종의 인자·수치·근거를 검증합니다. 일시 장애에는 재시도하고, 자료가 부족하면 확인한 내용과 한계를 반환합니다.
- **검증:** 회귀 테스트 **471개 통과**. 실제 모델에서 발견한 RSI 누락·조회 범위 확대·거래량 설명 문제를 수정하고, 해당 사례 **4턴을 실제 모델·시세로 재검증**했습니다. [수정 전후 기록](projects/stock-live-check.md)
- **추가 실험:** Logistic Regression·Ridge 예측 모델을 비교했습니다. 시간 순서 평가에서 개선이 일관되지 않아 기준 모델을 유지했습니다.

![실제 질문에 RSI와 기준일을 제공하는 수정 후 화면](assets/stock-live-rsi-fixed.jpg)

2026-12-08 주식 Agent 실제 실행 화면입니다. [RSI·거래량 시연과 확인 범위](assets/README.md#stock-agent-demo)

검증 자료: [주식 Agent 평가·예측 모델 비교](projects/stock-evidence.md) · [실제 실행 점검과 수정 전후 결과](projects/stock-live-check.md)

### Enterprise Work Assistant — RFP 요구사항 분석

**NVIDIA AI CAMPUS · 3인 팀 프로젝트 · Python · Transformers / PEFT · Streamlit**

제안요청서에서 요구사항을 추출하고, 중복·유사 관계를 분류해 원문 근거와 함께 그룹화·요약하는 서비스입니다.

- **역할:** 기획, 아키텍처 설계, 백엔드 구현과 추론 개선 실험을 담당했습니다.
- **후속 개선:** AI 개발 도구와 협업해 그룹 요약·판정 이유·원문을 나누어 보여주는 검토 UI를 보완했습니다. 같은 기능·조건인지 먼저 비교하고, 양방향 검토와 시간 표현 비교를 추가했습니다. 가중치를 재학습한 변경은 아닙니다.
- **실제 시연:** 가상 RFP 6건을 추출해 15쌍을 비교했습니다. 로그인 인증과 접속 이력을 서로 다른 그룹으로 나누고, 로그인 두 문장의 중복 판정과 근거를 원문과 함께 보여줍니다.
- **최신 검증:** 새 합성 30쌍에서 기대 라벨 일치 **정방향 26/30·역방향 24/30**. ‘미만/이내’ 중복 오탐 등이 남아 **내부 품질 기준은 미충족**이며, 원문 대조를 전제로 한 검토 보조 도구입니다. [평가 조건·남은 오류](projects/rfp-validation.md)
- **과거 속도 개선:** 반복 비교용 18쌍에서 라벨 조기 종료로 **51.429초 → 3.376초**, 판정과 Macro F1 0.9218 유지. 상세 생성 1회와 빠른 판정 3회 중앙값 비교로 로딩·준비 실행·그룹 요약은 제외했습니다. 최신 품질 개선 모드의 성능 수치와는 구분합니다.

![로그인 두 문장의 중복 판정과 모델 근거를 원문으로 대조하는 실제 화면](assets/rfp-03-login-duplicate.jpg)

[4단계 실제 시연·실행 방법](projects/rfp-demo.md) · [현재 시연 코드](https://github.com/J-denics/enterprise-work-assistant/tree/4eaf5906b09aae1889c7232327dae572ec2d9ff3) · [과거 추론 실험 근거](projects/rfp-inference-evidence.md)

## 경력과 학습

- **㈜이씨오 / 정보시스템사업부:** 2023.06~2026.10. 공공 시스템 구축·연계·배치·데이터 성능 개선.
- **샌드박스 / 시스템 운영:** 2023.01~2023.06. KB FCC IVR 유지보수. 운영 경험을 포함한 총 경력은 이력서 기준 3년 10개월입니다.
- **실무 기술:** Java, Spring·Spring Boot, Spring Batch, 전자정부표준프레임워크, SQL, MySQL·Oracle·Tibero, Linux, WEB/WAS.
- **AI 프로젝트 적용:** Python, Ollama, Qwen, Transformers·PEFT, QLoRA, scikit-learn, Streamlit. 적용 범위는 각 프로젝트에 설명했습니다.
- **교육:** NVIDIA AI CAMPUS AX 수강 중, 2026.10~2027.04 예정.
- **학습:** 머신러닝·딥러닝·컴퓨터비전·LLM을 학습했고, 현재 하네스 엔지니어링을 배우고 있습니다.

[AI 학습 노트](https://ml-step-lab-denics-20261123.humbleorbit48.chatgpt.site/#/)는 ChatGPT 로그인이 필요합니다. [학습과 프로젝트 연결](learning/README.md)

2026-12-08 기준. 프로젝트별 구현 범위, 평가 조건과 남은 과제는 상세 문서에 기록했습니다.
