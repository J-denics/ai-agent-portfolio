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
| **Enterprise Work Assistant — RFP** | [문제·역할·추론 개선](projects/enterprise-work-assistant.md) | [웹 화면 실행](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/guide_app.md) · [모델 추론 실행](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/guide_inference.md) | [아키텍처·추론 시간 그래프](assets/README.md#rfp-results) |

주식 Agent는 실제 실행 화면을 제공합니다. RFP는 설계도와 실험 결과를 제공하며, 실제 실행 시연은 아직 포함하지 않았습니다.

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
- **설계:** 그룹화에 필요한 관계 라벨을 확정하면 생성을 종료하고, 그룹 요약은 원문을 사용해 별도로 생성했습니다. LoRA 병합 가속에는 기본 가중치의 정확한 복원 절차를 적용했습니다.
- **결과:** 반복 비교용 **18쌍 전체 추론 시간 51.429초 → 3.376초**, 판정과 Macro F1 0.9218 유지. 상세 생성 1회와 빠른 판정 3회 중앙값의 비교이며 모델 로딩·준비 실행·그룹 요약은 제외했습니다.
- **판단:** 속도와 판정 변화를 함께 검토하고, 효과가 일관되지 않은 종료 검사 최적화는 채택하지 않았습니다.

코드·검증 자료: [RFP 소스 코드](https://github.com/J-denics/enterprise-work-assistant/tree/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43) · [추론 실험 조건과 근거](projects/rfp-inference-evidence.md)

## 경력과 학습

- **㈜이씨오 / 정보시스템사업부:** 2023.06~2026.10. 공공 시스템 구축·연계·배치·데이터 성능 개선.
- **샌드박스 / 시스템 운영:** 2023.01~2023.06. KB FCC IVR 유지보수. 운영 경험을 포함한 총 경력은 이력서 기준 3년 10개월입니다.
- **실무 기술:** Java, Spring·Spring Boot, Spring Batch, 전자정부표준프레임워크, SQL, MySQL·Oracle·Tibero, Linux, WEB/WAS.
- **AI 프로젝트 적용:** Python, Ollama, Qwen, Transformers·PEFT, QLoRA, scikit-learn, Streamlit. 적용 범위는 각 프로젝트에 설명했습니다.
- **교육:** NVIDIA AI CAMPUS AX 수강 중, 2026.10~2027.04 예정.
- **학습:** 머신러닝·딥러닝·컴퓨터비전·LLM을 학습했고, 현재 하네스 엔지니어링을 배우고 있습니다.

[AI 학습 노트](https://ml-step-lab-denics-20261123.humbleorbit48.chatgpt.site/#/)는 ChatGPT 로그인이 필요합니다. [학습과 프로젝트 연결](learning/README.md)

2026-12-08 기준. 프로젝트별 구현 범위, 평가 조건과 남은 과제는 상세 문서에 기록했습니다.
