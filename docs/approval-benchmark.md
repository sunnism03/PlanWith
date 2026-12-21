# 승인 멱등성 재현 벤치마크

## 배경과 검증 기준
- 기존: `c07efbdde309232b0dd389b301236ae86c29e9b8` — Redis 추천안 조회 후 항목별 저장, 승인 성공 후 토큰 재사용 가능, Ledger/전체 트랜잭션 없음.
- 고도화: `58e17ae92617268d981130722f7554349fdbe0eb`, PR #1 — 불변 READY/SHA-256, 120초 Redis Lua 임대, Ledger UNIQUE, 트랜잭션, 완료 결과 재생, 커밋 후 정리.
- 시작점: develop `317a071063e7cd5f2f52bd70b3e2aa4f8ef6a0be`.
- 기존 문서 38 tests 및 동시 100건 중복 0은 2026-10-23의 과거 실행 기록이다. 신규 성과로 복사하지 않는다.
- 저장소 Issues 비활성화로 이슈 생성 API 410. 이 문서 및 실험 브랜치에 계획을 남긴다.

## 실행 가능한 범위 (1차)
서비스 계층 TODO 승인 (합성 데이터, 실제 MySQL 8.0.40 / Redis 7.2, Hikari pool 20, Java 17).
A BASELINE_TODO는 기존 코드의 TODO 경로를 재구성 (실제 기존과 동일 계열의 PersonalTodoService 및 2회 Redis 조회, 현 스키마/동일 테스트 환경). 기존 커밋 바이너리 자체가 아니므로 정확한 역사적 before/after 수치로 해석하지 않는다.
B REDIS_ONLY_TODO는 A에 실제 LUA 임대/커밋 후 정리를 추가(영속 결과 없음).
C DB_ONLY는 실제 ApprovalOrchestrator와 ApprovalPersistenceService를 사용하되 임대 동작만 test-only adapter로 대체.
D HYBRID 실제 develop 코드 그대로.
A/B는 실험 테스트 전용이며 서버에 추가되지 않는다.

동시 1/10/50/100, 동일 토큰/별개 토큰/완료 후 재호출, 별개 토큰 10개 동시 요청에서 항목 1/10/50/100, warm-up 10건 및 3 반복. 순서는 반복마다 순환. 모든 요청 초기 응답 및 PROCESSING 재시도(최대 12회, 5ms 지수 백오프 최대 250ms) 시간을 별도 기록한다. 추천안 생성/seed/테이블 초기화는 타이밍에서 제외. 항목별 고유 제목으로 실제 DB 행 중 중복/누락을 확인한다. C/D는 기대 행 수, 중복 0, 누락 0, 모든 요청 완료를 assert한다. replay ID 일치 및 장애 주입은 별도 기존 ApprovalIntegrationTest에서 검증. B는 완료 후 replay할 Ledger가 없으므로 MISSING이 발생할 수 있으며 성공으로 집계하지 않는다.

## 실행 명령
Docker Engine + Java 17 필요. 네트워크 최초 Gradle 의존성 및 Docker 이미지 다운로드 필요. 운영 설정/비밀 없이 동작하도록 작성.
```bash
./gradlew test --tests '*ApprovalIntegrationTest' --tests '*ApprovalOrchestratorTest' --tests '*ApprovalHttpTest' --tests '*ApprovalLedgerRepositoryTest'
APPROVAL_BENCHMARK=1 ./gradlew test --tests '*ApprovalBenchmarkTest' --rerun-tasks
```
PowerShell: `$env:APPROVAL_BENCHMARK='1'; .\gradlew.bat test --tests '*ApprovalBenchmarkTest' --rerun-tasks`.

결과: `build/approval-benchmark/requests.csv`, `summary.csv`, `environment.txt`, Gradle XML. 요청 단위 p50/p95/p99는 nearest rank이며 실패와 대기 포함. 작은 표본의 p99 해석 제한. logical_rps는 전체 논리 요청 / wall time, successful_rps는 CREATED+REPLAY / wall time. Hibernate 준비 statement/transaction 수는 서비스 전체 통계(물리 SQL 실행 횟수/쓰기 트랜잭션 진입과 동일 아님). MySQL InnoDB global lock wait ms 차이(-1=미지원). 요청 식별자는 익명 worker index.
 
## 추가 단계 (미완료)
- 원본 커밋 바이너리 A vs D의 동일 환경 직접 실행, EVENT/Alarm 포함, 실제 HTTP/JMeter 경로, 단일 Redis 임대 만료 및 ACK 유실 B/C/D 대조, SQL 쿼리 실제 count / 승인 write 진입 수, 컨테이너 리소스 분리 및 장시간 반복.
- 기존 통합 테스트는 현 Hybrid의 실제 저장소 기반 장애·경쟁 시나리오이며 4개 군에 대한 신규 전체 장애 실험을 대체하지 않는다.

## 현재 실행 기록
현재 로컬 실행기에는 Java 21만 있으며 Docker, MySQL, Redis, Gradle 및 의존성 캐시가 없다. 실제 Java/MySQL/Redis 벤치마크는 이 환경에서 실행되지 않았다. 신규 개선율은 N/A. 별도 비배포 CI 워크플로 실행 가능 여부를 확인한다.

## 2026-12-21 실행 결과 (측정 완료: 1차 TODO 서비스 계층)

- [CI 1차](https://github.com/sunnism03/PlanWith/actions/runs/50732066239): compileJava/compileTestJava 성공. 단위/HTTP/UNIQUE 17개 통과, 통합 테스트 initializationError 1건 (Docker 29 min API 1.40 vs client 1.32). 벤치마크 미실행.
- [CI 2차](https://github.com/sunnism03/PlanWith/actions/runs/50732278779), 실행 SHA `e39a2e5f1c71cccce496ba6892bd7671a2a0b4e6`: CI에서만 Docker API 1.44 적용. Java 17.0.21.1, Linux amd64, 4 CPU, MySQL 8.0.40, Redis 7.2-alpine, Hikari 20. 승인 회귀 37/37 통과(통합 20, orchestration 8, HTTP 8, UNIQUE 1, 0 fail/error/skip); context smoke 1개는 선택 실행 대상 아님. 신규 벤치마크 JUnit 1/1 통과(35.225s). 192개 측정 케이스, 6,276 논리 요청, 7,324 총 시도(warm-up 제외).
- 원자료: [summary CSV](../benchmarks/approval/2026-12-21-summary.csv), [requests CSV](../benchmarks/approval/2026-12-21-requests.csv), [CI 전체 아티팩트](https://github.com/sunnism03/PlanWith/actions/runs/50732278779/artifacts/17408812174), [회귀 XML](https://github.com/sunnism03/PlanWith/actions/runs/50732278779/artifacts/17408567751).

### 동일 토큰 동시 100 요청, 2개 TODO, 3회 반복
행/완료는 3회 합계, 시간·처리량·Hibernate 카운터·InnoDB 락 대기값은 회차별 측정의 중앙값. 정상 기대 신규 행 6개.

| 군 | 신규 행 | 중복 | 완료/300 | 최종 p95 ms | 성공 RPS | Hibernate tx | 락 대기 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 600 | 594 | 300 | 163.726 | 574.423 | 200 | 0 |
| B | 6 | 0 | 3 | 19.576 | 43.679 | 2 | 0 |
| C | 6 | 0 | 300 | 66.872 | 1082.386 | 22 | 213 |
| D | 6 | 0 | 300 | 76.716 | 1089.722 | 1 | 0 |

D vs A: duplicate 594→0 (100% 감소), 최종 p95 -53.14%, 성공 응답 RPS +89.71%. A의 성공은 중복 저장된 요청 포함. B의 낮은 p95는 297건 MISSING 실패 포함이므로 우수 성능으로 해석하면 안 됨. C와 D는 완료/재생 300/300, D는 DB 경쟁 비용(관측된 Hibernate transaction 22→1, 락 대기 중앙값 213→0ms)을 줄였지만 최종 p95는 C보다 14.72% 높았고 RPS는 0.68% 증가. 이 지표는 Hibernate 통계이지 승인 쓰기 진입 카운터가 아님.

### 별개 토큰 동시 100 요청, 2개 TODO
| 군 | 완료/300 | 최종 p95 ms | 성공 RPS | Hibernate prepared statement |
| --- | ---: | ---: | ---: | ---: |
| A | 300 | 168.554 | 571.341 | 400 |
| B | 300 | 140.406 | 693.072 | 400 |
| C | 300 | 193.517 | 264.598 | 1200 |
| D | 300 | 158.720 | 302.118 | 1200 |

모든 군 600 신규 행, 중복 0. D vs A: p95 -5.83%, 성공 RPS -47.12%, prepared statement 400→1200(3배). 정상 요청에서 처리량 비용이 있으므로 무조건 성능 향상이라 주장하지 않음.

### 완료된 토큰 재요청 동시 100건
| 군 | 신규 중복행 (3회 합) | 완료/300 | 최종 p95 ms | 성공 RPS |
| --- | ---: | ---: | ---: | ---: |
| A | 600 | 300 | 196.517 | 498.155 |
| B | 0 | 0 | 1.585 | 0 |
| C | 0 | 300 | 11.147 | 1458.011 |
| D | 0 | 300 | 12.888 | 1674.022 |

D vs A: 중복 600→0, p95 -93.44%, 성공 RPS +236.04%. B는 전부 MISSING, 대체 불가. 총 48 케이스/군: A 중복 1908, B/C/D 중복 0; C/D 1569/1569 완료, B 615/1569 완료. A의 성공 응답은 정합성 보장과 동의어가 아니다.

### 결론 및 한계
정합성/재시도 안정성 개선 확인. Hybrid는 DB-only 대비 락 경합 완화가 관측되나 더 빠른 p95를 보장하지 않는다. 정상 요청 처리량 감소 및 추가 DB statement 비용을 후속 최적화 후보로 남긴다. A는 c07efbd의 TODO 승인 경로를 현재 환경에서 재구성한 대조군이며 원본 바이너리 별도 실행 아님. 서비스 계층, 합성 TODO 데이터, 단일 4 CPU CI, 3회 반복·작은 표본; 실제 운영/HTTP/JMeter/EVENT 비교군/4군 chaos 결과로 확장 해석 금지. 기존 실제 MySQL/Redis 통합 20개는 Hybrid 장애/경쟁 검증에 해당한다. 운영 코드/배포 변경 없음.
