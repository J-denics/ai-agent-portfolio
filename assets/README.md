# 화면과 결과 자료

[포트폴리오](../README.md) · [자료 출처·해시](MANIFEST.json)

이 문서는 **주식 Agent와 RFP 프로젝트의 화면·그림·실험 결과를 모은 자료집**입니다. 프로젝트 소개와 실행 방법은 [메인 README의 프로젝트별 안내](../README.md#주요-프로젝트)에서 확인할 수 있습니다.

[주식 Agent 실제 시연](#stock-agent-demo) · [RFP 실제 시연](#rfp-demo) · [RFP 과거 설계·실험](#rfp-results)

2026-12-07 로컬 프로젝트의 기존 그림·화면을 선별하고, 보관된 실험 기록으로 비교 그래프를 만들었습니다. 이후 현재 공개 코드의 실제 실행 점검 화면도 추가했습니다.

<a id="stock-agent-demo"></a>

## 주식 Agent — 수정 후 실제 동작

![세 질문으로 이어지는 실제 대화 시연](stock-agent-demo.gif)

2026-12-08 실제 `qwen2.5:7b`·시세·OpenDART에 연결해 세 질문을 이어서 보낸 화면 녹화입니다. ① 삼성전자 주가·RSI·기준일 ② “그럼 SK하이닉스는?”(회사만 바꾼 후속 질문) ③ 두 회사의 2025년 연간 연결 매출·영업이익 비교. 1.6배속으로 줄였고 화면 내용은 편집하지 않았습니다. 녹화는 첫 답변이 나오는 중에 시작했습니다.

2026-12-08 공개본을 실제 `qwen2.5:7b`와 시세에 연결해 브라우저에서 두 질문을 보냈습니다. 반환 일봉 기준일은 2026-12-07이며, 전날 검사와 기준일·수치가 다릅니다.

![요청한 RSI 43.89와 기준일을 답변하는 실제 화면](stock-live-rsi-fixed.jpg)

RSI와 기준일만 요청하면 두 값을 본문에 표시합니다. 조회 내역에서도 주가·지표만 사용한 것을 확인했습니다. 질문·답변·조회 내역 영역을 브라우저 캡처 기능으로 저장했으며 화면 내용은 수정하지 않았습니다.

![같은 종목의 거래량을 평균과 비교하고 기존 자료를 재사용하는 실제 화면](stock-live-volume-fixed.jpg)

회사 이름을 생략한 후속 질문에서도 삼성전자를 유지했습니다. 이전 20거래일 평균의 90.42%, 평균 대비 -9.58%를 표시하고, 앞서 조회한 자료를 재사용했습니다. 거래량만으로 매수세·매도세 우위를 판단하지 않는 설명도 표시됐습니다.

[시연 조건·소스 해시·관찰값](../projects/evidence/stock-ui-demo.json). 이번 두 질문은 시연 확인이며 미사용 질문 세트의 정확도 평가가 아닙니다. DART 정상 조회는 확인하지 않았습니다.

## 주식 Agent — 수정 전 문제 재현

![RSI 요청이 답변에서 누락된 실제 실행 화면](stock-live-rsi-gap.jpg)

실제 `qwen2.5:7b`와 시세 제공처를 연결한 2026-12-07 화면입니다. 질문은 RSI와 기준일을 요청했으나 답변 본문에 RSI가 빠졌고 오른쪽 근거 패널에는 RSI 46이 표시됐습니다. 이 화면은 수정 전 문제 재현 기록입니다. 공개본 보완 후 같은 질문을 실제 모델로 재검증해 RSI·기준일을 확인했습니다. [수정 전후 기록](../projects/stock-live-check.md)

## 주식 Agent — 기존 화면

### 사업연도 변경과 대화 상태

![사업연도를 바꾸는 후속 질문과 대화 맥락 표시](stock-followup.png)

사용자의 “2025년으로 바꿔줘” 요청과 사업연도·보고서·재무 기준이 표시된 화면입니다. 로컬 `preview-conversational-agent.png`를 편집 없이 사용했습니다.

### 해석을 확인하지 못했을 때 원문 근거 제공

![해석 대신 검색된 공시 원문과 확인 범위를 제공하는 화면](stock-source-fallback.png)

화면에는 질문에 충분히 답하는 해석을 확인하지 못해 원문 발췌를 제공한다는 안내와 본문 근거 패널이 보입니다. 로컬 `preview-disclosure-source.png`를 편집 없이 사용했습니다.

두 이미지는 기존 화면 구성과 표시 방식을 설명하는 자료입니다. 캡처 당시의 정확한 코드 버전·실행 조건은 확인하지 않았으며, 화면 속 재무 수치와 답변의 정확성을 이번 작업에서 재검증하지 않았습니다. 현재 공개 코드의 새 실행 결과나 답변 품질 평가로 사용하지 않습니다.

<a id="rfp-demo"></a>

## RFP — 최신 판정 정책의 실제 시연

2026-12-08 공개용 가상 RFP를 실제 Qwen3-1.7B·기존 QLoRA Adapter·`function_v3`로 분석했습니다. 화면 내용은 편집하지 않았습니다.

![가상 PDF에서 요구사항 6건 추출](rfp-01-extraction.jpg)

![분석 개요와 로그인 그룹](rfp-02-overview.jpg)

![로그인 두 문장의 중복 판정·근거·원문](rfp-03-login-duplicate.jpg)

![로그인 인증과 접속 이력의 무관 판정·원문](rfp-04-auth-history.jpg)

[입력 PDF](rfp-review-demo.pdf) · [시연 순서·실행 방법](../projects/rfp-demo.md) · [전체 분석 JSON](../projects/evidence/rfp-demo-analysis.json) · [출처와 해시](../projects/evidence/rfp-ui-demo.json)

이 예시는 개선에 사용한 개발 문서입니다. 새 합성 30쌍 검증은 정방향 26/30·역방향 24/30으로 내부 기준을 충족하지 못했으며, ‘미만/이내’ 중복 오탐 등이 남아 있습니다. [검증 결과와 한계](../projects/rfp-validation.md)

<a id="rfp-results"></a>

## RFP — 과거 설계와 실험 결과

### 기존 아키텍처 그림

![RFP 서비스 실행과 모델 학습·평가 구조](rfp-architecture.png)

기존 발표용 시스템 설계도입니다. 실제 서비스 화면 캡처와는 구분합니다. 그림의 test는 학습에서 제외한 자료이며, 이후 여러 최적화 실험에서 반복 사용했습니다. [평가 조건과 버전](../projects/rfp-inference-evidence.md)

### 보관된 추론 시간 비교

![동일 18쌍에서 상세 생성 51.429초와 빠른 판정 3.376초를 비교한 그래프](rfp-inference-time.png)

S12-test 기록의 상세 생성 1회와 빠른 판정 3회 중앙값을 비교했습니다. 모델 로딩·준비 실행·그룹 요약·파일 저장을 제외한 18쌍 전체 추론 시간입니다. 이 과거 속도 실험의 GPU 측정은 재실행하지 않았습니다.

원본 발췌: [rfp-inference-review.json](../projects/evidence/rfp-inference-review.json)

그림 생성 코드: [plot_rfp_inference.ps1](../scripts/plot_rfp_inference.ps1). Windows PowerShell 5.1의 기본 .NET 차트 라이브러리를 사용합니다. 포트폴리오 최상위에서 실행합니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/plot_rfp_inference.ps1
```

기존 화면 3개는 원본 바이트와 일치하며 출처·SHA-256을 남겼습니다. 개인정보·API 키가 화면에 노출되는지 육안으로 확인했고, 복사한 PNG에는 텍스트·EXIF 메타데이터 청크가 없었습니다.
