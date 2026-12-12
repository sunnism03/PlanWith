# 개발·배포 안내

## 환경
Java 17, Spring Boot 3.3.5, Gradle Wrapper, Spring MVC/Data JPA/Security, MySQL, Redis, JWT, Jackson, Springdoc. 테스트는 JUnit, H2 및 Testcontainers를 사용한다. 실제 MySQL/Redis 통합 테스트에는 Docker가 필요하다. 이 저장소는 백엔드이며 프런트엔드는 별도 저장소다.

## 실행 및 검사
저장소 루트에서 실행한다. Windows는 gradlew.bat 사용.
- ./gradlew --version : Java/Gradle 환경 확인
- ./gradlew test --tests '*ApprovalOrchestratorTest' : 승인 단위 테스트
- ./gradlew test --tests '*ApprovalHttpTest' : HTTP 계약
- ./gradlew test --tests '*ApprovalIntegrationTest' : 실제 DB/Redis 통합
- ./gradlew clean test bootJar : 전체 검증 및 패키징
- ./gradlew bootRun : 로컬 설정 준비 후 실행
위 명령은 저장소의 Gradle 설정 및 기존 문서에 근거하며 이번 문서 작업에서 실행한 결과는 아니다. application.yaml, application-dev.yaml, application-test.yaml은 배포 워크플로에서 Secrets로 생성한다. 로컬 설정은 실제 코드의 설정 키와 프로필을 확인하여 별도로 마련하고 비밀값을 커밋하지 않는다. 포트·DB 접속·LLM 인증은 해당 환경 설정에 따른다.

## 구조
| 경로 (src/main/java/com/JAI 기준) | 책임 |
|---|---|
| chatbot/controller, chatbot/service, chatbot/mapper | 요청, 의도 분석, LLM 호출, 응답 변환 |
| chatbot/approval | Ledger, Redis 임대, 승인 오케스트레이션·트랜잭션 |
| event, todo | 개인·그룹 일정/투두 |
| group, category | 그룹·초대·카테고리 |
| user, alarm, global | 인증·사용자, 알림, 공통 응답·유틸 |
| src/test/java/com/JAI/chatbot | 승인 HTTP·단위·통합 테스트 (저장소 루트 기준) |

현재 ChatbotController.message는 saveRequest → analyzeIntention → createResponseJson을 호출한다. 모델 호출 최적화는 이 흐름을 baseline으로 검증한다. 승인 설계와 SQL 적용은 [기존 문서](chatbot-approval-idempotency.md)를 참조한다.

## 배포와 장애
.github/workflows/gradle.yml은 develop/main push에서 develop을 checkout하고 Secrets 설정 생성 후 clean build -x test, AWS S3 업로드, CodeDeploy EC2 배포를 실행한다. 현재 워크플로는 테스트를 생략하므로 배포 성공을 테스트 통과로 간주하지 않는다. 문서 병합도 트리거 대상이다. 배포 전 전체 테스트 및 스테이징 확인, DB 백업과 승인 Ledger SQL 적용을 검토한다. 구버전 승인 서버 혼용이나 Ledger 삭제로 롤백하지 않는다. 장애 시 HTTP 상태, 요청 상관 ID, DB/Redis 오류, 락 대기, 외부 API 지연을 민감정보 없이 확인한다.
성능 측정과 증빙은 [PERFORMANCE.md](PERFORMANCE.md).
