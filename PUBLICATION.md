# 공개 코드와 근거 자료 안내

[포트폴리오](README.md)

2026-12-08 [GitHub 공개 저장소](https://github.com/J-denics/ai-agent-portfolio)에 업로드했습니다. 비로그인 상태에서 README와 수정 후 시연 이미지가 표시되는 것을 확인했습니다. RFP 코드는 기존 공개 저장소의 고정 커밋으로 연결했습니다. [첫 공개 커밋과 확인 기록](projects/evidence/github-publication.json)

2026-12-08 RFP 시연을 추가하고, 개선 코드를 [PR #5](https://github.com/J-denics/enterprise-work-assistant/pull/5)로 RFP 저장소의 `main`에 병합했습니다. 포트폴리오는 시연 당시의 고정 커밋으로 연결합니다. 메인 README·시연 문서와 이미지 4장의 비로그인 표시, 코드·검증 원본 링크를 확인했습니다. [RFP 공개 확인 기록](projects/evidence/rfp-publication-check.json)

## 읽는 순서

| 목적 | 문서·자료 |
| --- | --- |
| 경력과 프로젝트 핵심 요약 | [메인 README](README.md) |
| SQL 튜닝·연계·서비스 구축 경험 | [백엔드 경력](career/backend.md) |
| 도구·대화 상태·복구 설계 | [주식 Agent 사례](projects/korean-stock-ai.md) |
| 주식 Agent 실행·코드 확인 | [소스 묶음](code/korean-stock-agent/README.md) |
| 주식 평가·모델 채택 판단 | [평가 근거](projects/stock-evidence.md) |
| 현재 공개 코드의 실제 실행 결과·보완 항목 | [실행 점검](projects/stock-live-check.md) |
| RFP 설계·추론 개선 | [RFP 사례](projects/enterprise-work-assistant.md) |
| RFP 실제 시연·입력 PDF·실행 방법 | [시연 가이드](projects/rfp-demo.md) |
| RFP 최신 검증·오류 사례 | [30쌍 검증](projects/rfp-validation.md) |
| RFP 과거 실험 조건·버전·원본 해시 | [상세 근거](projects/rfp-inference-evidence.md) |
| 기존 화면·설계도·실험 그래프 | [화면과 결과 자료](assets/README.md) |

## 포함한 자료

- 주식 Agent: 앱 Python 24개, 웹 파일 3개, 테스트 28개, 평가 도구 2개·질문 세트 2개. 총 59개 파일과 공개용 안내 문서. 원본에서 선별한 57개 중 3개 모듈 수정, 새 모듈·테스트 파일 2개 추가.
- 주식 실험: 과거 Agent 검사와 예측 모델 비교의 지표·출처 해시 발췌.
- RFP: 과거 속도 실험 원본 11개의 발췌, 최신 UI·판정 정책의 고정 코드 링크, 공개용 가상 PDF, 실제 분석 JSON, 새 30쌍 검증 요약과 원본 링크.
- 경력·학습: 공개할 성과와 학습 상태를 정리한 문서.
- 화면·결과: 기존 주식 Agent 화면 2개, 수정 전 문제 재현 화면 1개, 수정 후 실제 시연 화면 2개, RFP 실제 시연 화면 4개, 설계도 1개, 기존 실험 JSON으로 생성한 추론 시간 그래프 1개. [출처·해시](assets/MANIFEST.json)

## 제외한 자료

API 키와 설정 비밀값, 수집 DB·캐시·수정 피드백, 로그, 원본 전체 대화, 모델 가중치와 실행 환경, 회사 코드·고객 데이터·이력서 원본은 포함하지 않았습니다. 주식 예측 모델의 전체 수집·학습 환경과 미사용 최종 질문 세트도 제외했습니다.

파일은 명시한 목록에서 복사했고 `.gitignore`에 실행 중 생기는 데이터·모델·결과 디렉터리를 추가했습니다. 공개 후보에서 비밀값 형태와 개인 경로를 점검하며, 테스트의 합성 인증정보는 실제 키와 구분합니다. [파일별 목록](code/korean-stock-agent/SOURCE_MANIFEST.json) · [점검 기록](projects/evidence/stock-publication-check.json)

`.gitattributes`는 줄바꿈 자동 변환을 끄고 원본 바이트를 보존합니다. 다른 운영체제에서 내려받아도 기록한 SHA-256과 대조할 수 있도록 했습니다.

## 확인 상태

- 주식 Agent 회귀 테스트 471개 통과. 수정 전 실제 5턴·브라우저 입력에서 발견한 요청 충족 문제를 보완하고, 수정 후 실제 Ollama·시세 조회 4턴에서 요청 지표·회사 전환·조회 범위를 확인했습니다.
- RFP: 최신 고정 정책으로 가상 문서의 15쌍을 실제 분석해 화면·원문·결과 다운로드를 확인했습니다. 새 30쌍 검증과 자동 테스트 195개 통과 기록을 연결했습니다. 과거 18쌍 속도 실험은 재실행하지 않았습니다. 최신 30쌍은 내부 품질 기준 미충족이며, 실패 사례도 공개합니다.
- 과거 평가와 현재 공개 준비본의 버전 차이를 근거 문서에 표시했습니다.
- 기존 화면·설계도·실험 그래프와 현재 코드의 실제 점검 화면을 추가했습니다. 확인된 답변 문제의 코드 수정과 재검증을 반영했습니다. DART 정상 조회 검증은 보류했으며, 별도 질문 세트 평가·이력서 원본 수정은 후속 작업입니다. 2026-12-08에는 실제 브라우저에서 RSI·거래량 후속 질문을 확인하고 정상 동작 화면 두 장을 추가했습니다.
