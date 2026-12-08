# 대화 평가 도구

[앱 실행 안내](../README.md) · [기존 결과와 버전 구분](../../../projects/stock-evidence.md)

이 폴더에는 원본 프로젝트의 평가 도구 2개와 각각의 개발용 질문 세트를 포함했습니다. 과거 실행 결과의 전체 답변·대화·근거 원문은 복사하지 않았습니다.

| 파일 | 용도 |
| --- | --- |
| [run_conversation_eval.py](run_conversation_eval.py) / [conversation_cases.ko.json](conversation_cases.ko.json) | 현재 대화형 경로의 후속 질문·조건 유지·출처와 요구조건 검사 |
| [run_eval.py](run_eval.py) / [cases.ko.json](cases.ko.json) | 구형 `facts-v1` 경로의 독립 질문 평가와 회귀 검사 |

## 실제 대화 평가 예시

앱 실행 폴더에서 별도 서버를 시작한 뒤 해당 주소로 평가합니다. 모델과 데이터 제공처를 실제 호출하므로 실행 시간과 결과는 환경에 따라 달라집니다.

```powershell
python -X utf8 server.py --port 8771
```

다른 터미널에서 앱 실행 폴더로 이동해 실행합니다.

```powershell
python -X utf8 evaluation/run_conversation_eval.py --url http://127.0.0.1:8771 --ids C01,C04 --output evaluation/results/conversation-smoke
```

JSON·HTML 결과는 `evaluation/results/`에 생성되며 Git 추적에서 제외합니다. 파일을 따로 공개할 때는 답변·출처·개인 입력의 포함 범위를 검토해야 합니다.

자동 검사는 상태·출처·수치·요구조건의 일부를 검사합니다. 문장 의미와 설명 품질은 별도 대조가 필요합니다. 공개된 질문 세트는 개발용이며 미사용 최종 평가로 취급하지 않습니다. 원본의 미사용 `intent_holdout.ko.json`은 이 묶음에 포함하지 않았습니다.

공개 준비본의 회귀 테스트는 기존 462개와 추가 9개를 합쳐 471개 통과했습니다. 위 평가 명령과 별도로 [실제 연결 점검과 수정 후 4턴 재검증](../../../projects/stock-live-check.md)을 수행했습니다. 이는 미사용 최종 질문 세트 평가가 아닙니다.
