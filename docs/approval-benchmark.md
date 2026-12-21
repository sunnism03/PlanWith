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
