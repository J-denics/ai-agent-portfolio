# Enterprise Work Assistant — RFP 요구사항 분석

**NVIDIA AI CAMPUS · 3인 팀 프로젝트**

[포트폴리오](../README.md) · [소스 코드](https://github.com/J-denics/enterprise-work-assistant/tree/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43) · [실험 근거](rfp-inference-evidence.md)

제안요청서에서 요구사항을 추출하고, 중복·유사 관계를 분류해 그룹과 요약으로 제공하는 LLM 문서 분석 서비스입니다. 검토자가 내용을 다시 확인할 수 있도록 원문 위치와 조건을 보존합니다.

## 문제

제안요청서의 관련 요구사항은 여러 위치에 흩어져 있어 반복해서 읽고 비교해야 합니다. 비슷한 문장을 묶더라도 서로 다른 조건이나 제약을 놓치지 않아야 합니다. 요구사항 수가 늘면 비교할 쌍도 증가하므로 분류 정확도와 처리 시간을 함께 관리해야 했습니다.

## 내 역할

- 서비스 기획과 전체 아키텍처 설계, 백엔드 구현.
- 상세 설명 생성과 관계 판정을 분리하는 추론 경로 구현·검증.
- 출력 길이·배치 크기·LoRA 병합을 비교하고, 판정 변화와 기본 가중치 복원 검토.
- 정확도·출력 오류·처리 시간과 실행 조건을 비교해 최적화 채택 여부 결정.

위 항목은 팀 프로젝트에서 담당한 범위입니다. 결과와 변경 방식은 로컬 코드·실험 기록을 바탕으로 정리했습니다.

## 구조와 설계 이유

![RFP 문서 분석과 별도 모델 학습·평가 구조](../assets/rfp-architecture.png)

기존 발표용 아키텍처 그림입니다. 그림의 test는 학습에서 제외한 자료이며, 후속 최적화 실험에서 반복 사용했습니다. [그림의 출처](../assets/README.md)

정해진 단계로 실행되는 문서 분석 파이프라인이며, 관계 분류와 요약의 역할을 나누었습니다.

### 관계 라벨이 확정되면 생성 종료

라벨 재학습 뒤 설명이 길어지면서, 같은 18쌍의 판정을 내는 데 더 오래 걸렸습니다. 그룹화에는 관계 라벨만 필요하고 요약은 원문에서 별도로 생성하므로, 모든 쌍의 상세 설명을 생성할 필요가 없었습니다.

같은 모델·프롬프트에서 라벨이 완성되면 생성을 종료하도록 변경했습니다. 라벨을 확정하지 못한 행은 상세 생성 경로로 처리하고 그 상태를 기록합니다.

### 병합 가속 뒤 기본 가중치를 정확히 복원

관계 분류에는 LoRA Adapter를 병합해 사용하고 그룹 요약에는 기본 모델을 사용합니다. BF16에서는 병합 때 더한 값을 다시 빼는 연산으로 원본 가중치가 정확히 복원되지 않을 수 있습니다.

병합 전 가중치를 CPU에 보관하고 분류 후 그대로 복원하도록 구성했습니다. 두 번째 모델을 GPU에 상주시킬 필요를 줄이면서, 예외·취소 시 복원과 복원 실패 후 재사용 차단도 처리했습니다.

### 그룹 전체의 관계와 원문 근거 보존

A–B, B–C가 관련 있다는 이유만으로 A–C까지 같은 그룹에 넣지 않습니다. 그룹을 합칠 때 모든 구성원 간 관계를 확인하고, 실패한 분류는 정상 라벨과 구분합니다. 요약과 함께 원문 위치와 보존할 조건을 남겨 검토할 수 있도록 했습니다.

## 결과와 판단

![상세 설명 생성과 라벨 조기 종료의 18쌍 전체 추론 시간 비교](../assets/rfp-inference-time.png)

기존 S12-test 기록으로 만든 비교 그래프입니다. 새 GPU 측정은 수행하지 않았습니다.

| 실험 | 결과 | 판단 |
| --- | --- | --- |
| 라벨 조기 종료 | 동일 18쌍 전체 추론 **51.429초 → 3.376초**, 판정·Macro F1 0.9218 유지 | 설명 생성량을 줄여 관계 판정 비용 절감 |
| LoRA 병합 | 문서 표본 32쌍, batch 4에서 **7.509초 → 5.266초** | 병합·복원 시간을 포함해 비교. 가중치 복원과 판정 변화 함께 검토 |
| 출력 한도 확대 | 화면 시험에서 384토큰에 잘리던 응답이 768 상한에서 완료 | 출력 완결성 개선. 처리 시간은 증가 |
| 종료 검사·토큰화 대안 | 대부분 0~2% 개선, 일부 조건에서 약 5.6% 저하 | 일관된 이득이 없어 미채택 |

조기 종료 비교는 상세 생성 1회·빠른 판정 3회 중앙값이며 로딩·준비 실행·그룹 요약을 제외했습니다. 병합 비교는 조합별 단일 측정이고, 문서 표본의 판정 2쌍이 바뀌었습니다. CPU 가중치 사본은 약 2.625GiB를 사용했습니다.

18쌍은 후속 실험에서도 반복 사용한 소규모 비교 자료입니다. 별도 미사용 RFP에 대한 일반화 성능과 전체 요약 품질 평가는 남아 있습니다. [상세 측정 조건·판정 변화·한계](rfp-inference-evidence.md)

## 코드와 근거

공개 코드는 아래 고정 커밋으로 연결했습니다. 실험별 실행 버전의 차이는 근거 문서에 구분했습니다.

| 확인할 내용 | 코드·자료 |
| --- | --- |
| 라벨 조기 종료와 상세 생성 대체 경로 | [src/inference.py](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/src/inference.py) |
| CPU 사본과 정확한 병합 복원 | [src/adapter_merging.py](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/src/adapter_merging.py) |
| 그룹 전체 관계 검사 | [src/grouping.py](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/src/grouping.py) |
| 준비 실행·CUDA 동기화·반복 측정 | [benchmark_inference_modes.py](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/scripts/benchmark_inference_modes.py) |
| 화면·추론 실행 방법 | [화면 가이드](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/guide_app.md) · [추론 가이드](https://github.com/J-denics/enterprise-work-assistant/blob/1cd0c9bb036e096723e9e9a0b6b4c2d6b071db43/guide_inference.md) |
| 원본 기록의 측정값·해시 | [발췌 JSON](evidence/rfp-inference-review.json) |

이 문서에는 기존 설계도와 실험 결과 그래프를 연결했습니다. 실제 서비스 실행을 새로 촬영한 시연 자료는 포함하지 않았습니다.
