# RFP — 실제 시연과 실행 방법

[포트폴리오](../README.md) · [프로젝트 소개·설계](enterprise-work-assistant.md) · [최신 품질 검증·남은 오류](rfp-validation.md)

2026-12-08 **ReqCheck의 실제 로컬 실행**을 촬영했습니다. 공개용 가상 RFP에서 요구사항을 추출하고, 모델 판정을 원문과 대조한 뒤 결과 JSON을 내려받았습니다. 입력에 예측값을 넣거나 화면의 답변을 편집하지 않았습니다.

## 시연 자료

| 자료 | 링크 |
| --- | --- |
| 입력 문서 | [가상 RFP PDF — 요구사항 6건](../assets/rfp-review-demo.pdf) |
| 실제 출력 | [전체 분석 JSON](evidence/rfp-demo-analysis.json) |
| 실행 조건·관찰값·파일 해시 | [시연 기록](evidence/rfp-ui-demo.json) |
| 시연 소스 코드 | [고정 커밋 4eaf590](https://github.com/J-denics/enterprise-work-assistant/tree/4eaf5906b09aae1889c7232327dae572ec2d9ff3) |

이 문서는 이미 개선 과정에서 사용한 **개발 예시**입니다. 아래 실행 성공을 일반 정확도로 해석하지 않습니다. 새 합성 30쌍에서는 26/30·24/30으로 내부 기준을 충족하지 못했습니다. [평가 조건과 오류 사례](rfp-validation.md)

## 1. 문서에서 요구사항 추출

![공개용 PDF에서 원문 번호와 위치를 보존해 요구사항 추출](../assets/rfp-01-extraction.jpg)

`요구사항 추출` 탭에서 PDF를 업로드하고 **요구사항 추출**을 누릅니다. 6건의 요구사항과 원문 번호·파일 페이지를 확인합니다. 로그인 인증 2건, 접속 이력 보관 2건, 데이터베이스 백업 1건, 월간 보고 1건으로 구성했습니다.

## 2. 전체 분석과 그룹 확인

![6개 요구사항과 4개 그룹을 표시하는 실제 분석 개요](../assets/rfp-02-overview.jpg)

`문서 분석 결과`에서 **의미·시간 조건 분석 (최신 개선)**을 선택하고 **문서 전체 분석**을 실행합니다. 15쌍을 비교해 2개의 묶인 그룹과 2개의 단독 항목을 만들었습니다. ‘확인이 필요한 그룹’은 검토 안내이며 정확도나 승인 점수가 아닙니다.

| 그룹 | 요구사항 | 관찰 결과 |
| --- | --- | --- |
| GROUP-001 | REQ-001·002 | 같은 비밀번호·일회용 인증번호 확인 의무를 중복으로 판정 |
| GROUP-002 | REQ-003·004 | 접속 이력 보관은 유사·관련, 1년/3년의 차이는 보존 |
| GROUP-003 | REQ-005 | 매일 데이터베이스 백업 — 단독 |
| GROUP-004 | REQ-006 | 월간 유지보수 보고 — 단독 |

## 3. 로그인 두 문장의 판정 근거 대조

![로그인 두 문장의 중복 판정과 모델 근거를 원문으로 확인](../assets/rfp-03-login-duplicate.jpg)

GROUP-001의 **묶인 근거**에서 `REQ-001 ↔ REQ-002`를 확인합니다. ‘비밀번호와 일회용 인증번호 확인’과 ‘같은 수단을 이용한 이중 인증 적용’을 중복으로 판정했습니다. 이유·조건 차이·두 원문을 함께 보여주며, 비교용 시간 변환과 단계별 원래 응답은 JSON에 보존합니다.

## 4. 로그인과 접속 이력이 분리된 이유 확인

![서로 다른 기능인 로그인 인증과 접속 이력 보관의 무관 판정](../assets/rfp-04-auth-history.jpg)

**다른 그룹과의 비교 확인**에서 `REQ-001 ↔ REQ-003`을 선택합니다. 로그인 인증과 접속 이력 보관은 서로 다른 기능으로 판정되어 같은 그룹에 묶이지 않았습니다. 검토자는 모델의 설명과 원문을 직접 대조할 수 있습니다.

## 실행 결과와 확인 범위

- 6개 요구사항, 전체 15쌍 처리, 최종 분류 실패 0건, 4개 그룹. 개발 예시의 예상 라벨과 15/15쌍이 일치했습니다.
- 분석 **64.104초**: 쌍 비교 61.413초, 그룹 요약 2.691초. 모델 로딩은 별도로 8.394초였습니다. 추출·사용자 조작·파일 다운로드 시간을 포함하지 않은 단일 실행이며 속도 벤치마크가 아닙니다.
- 접속 이력 1년/3년 쌍의 **추가 동등성 검토 1건은 실패**해 이전 v2의 유사·관련 판정을 유지했습니다. 최종 분류 성공과 추가 검토 성공을 구분하고, 경고·실패 응답을 공개 JSON에 남겼습니다.
- 출력의 개인 모델 경로와 원래 학습 데이터 경로 두 필드만 공개용 표기로 바꿨습니다. 요구사항, 판정, 단계별 응답과 경고는 변경하지 않았습니다.
- 촬영 환경: Windows, Python 3.13.18, RTX 5060 Laptop GPU 8GB, PyTorch 2.9.1+cu128, Transformers 4.57.6. Qwen3-1.7B와 기존 QLoRA Adapter에 `function_v3`를 적용했습니다.

## 실행 방법

**화면과 공개 JSON은 별도 설치 없이 열어 볼 수 있습니다.** 같은 최신 모델로 직접 추론하려면 NVIDIA CUDA 환경, 기본 모델 캐시와 기존 학습 Adapter·학습 메타데이터가 필요합니다. 가중치와 원래 학습 데이터는 이 공개 저장소에 포함하지 않았으므로 새로 clone만 해서는 같은 모델을 재현할 수 없습니다. 기본 모델만으로 실행하면 결과도 달라집니다.

준비된 모델 폴더가 있는 Windows PowerShell 환경의 예시입니다. `C:\path\to\model-project`는 실제 모델 폴더로 바꿉니다. 이 폴더에는 `.cache/huggingface/hub`와 `artifacts/rfp3-qlora-relabelled-20261127`의 Adapter 및 학습 결과가 있어야 합니다.

```powershell
git clone https://github.com/J-denics/enterprise-work-assistant.git
cd enterprise-work-assistant
git checkout 4eaf5906b09aae1889c7232327dae572ec2d9ff3
uv sync --locked --extra training --python 3.13
$env:REQCHECK_MODEL_ROOT = 'C:\path\to\model-project'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
uv run --locked --extra training python -m streamlit run src/app.py --server.port 8502 --server.address 127.0.0.1 --browser.gatherUsageStats false
```

[로컬 화면](http://127.0.0.1:8502/)에서 위 1~4단계를 진행하고, 마지막에 **전체 분석 JSON 다운로드**를 누릅니다. `검토할 그룹`·검색·원문 대조는 저장된 결과를 탐색하며 추론을 다시 실행하지 않습니다.

[상세 앱 가이드](https://github.com/J-denics/enterprise-work-assistant/blob/4eaf5906b09aae1889c7232327dae572ec2d9ff3/guide_app.md) · [최초 모델 준비·CLI 추론](https://github.com/J-denics/enterprise-work-assistant/blob/4eaf5906b09aae1889c7232327dae572ec2d9ff3/guide_inference.md). CLI에서 최신 정책을 쓰려면 `--decision-policy function_v3`를 지정합니다. 화면의 88/9/18은 과거 가중치 학습·검증·평가 건수이며 새 30쌍 검증 결과가 아닙니다.

## 면접에서 설명할 핵심

“요구사항을 묶는 결과만 보여주면 사용자가 판정을 이해하기 어려웠습니다. 그래서 그룹 개요, 묶인 이유, 조건과 원문을 대조하는 화면을 구성했습니다. 주제가 같아도 기능이 다르면 분리하고, 같은 의무의 다른 표현은 양방향으로 확인하도록 추론을 보완했습니다. 개발 예시에서는 개선을 확인했지만 새 30쌍에는 경계 표현과 입력 순서 오류가 남아, 판정 근거와 실패를 보존하는 검토 보조 도구로 제시했습니다.”
