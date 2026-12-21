"""Build only in a disposable directory from pinned source trees."""
import os, subprocess, sys
from pathlib import Path

work = Path(sys.argv[1]).resolve()
old = "c07efbdde309232b0dd389b301236ae86c29e9b8"
new = "317a071063e7cd5f2f52bd70b3e2aa4f8ef6a0be"
for v in 'ADBC':
    target = work/v
    target.mkdir()
    sha = old if v in 'AB' else new
    archive = subprocess.check_output(['git','archive',sha])
    subprocess.run(['tar','-x','-C',target],input=archive,check=True)
    chat = target/'src/main/java/com/JAI/chatbot'
    if v == 'B':
        path = chat/'controller/ChatbotController.java'
        s = path.read_text().replace('private final ChatbotService chatbotService;', '''private final ChatbotService chatbotService;
    private final org.springframework.data.redis.core.StringRedisTemplate benchRedis;''')
        i = s.index('        chatbotService.validateAcceptAlarm(')
        s = s[:i] + '''        String id = token.getToken(), prefix = "approval:{" + id + "}:";
        String owner = java.util.UUID.randomUUID().toString();
        String claim = "local json = redis.call('GET', KEYS[1]); if not json then return 410 end; " +
            "local data = cjson.decode(json); if data.userId ~= ARGV[1] then return 403 end; " +
            "if data.approvalState ~= 'READY' or data.token ~= ARGV[3] then return 409 end; " +
            "if not redis.call('SET', KEYS[2],ARGV[2],'NX','PX',120000) then return 202 end; return 201";
        var keys = java.util.List.of(prefix + "proposal", prefix + "lease");
        Long status = benchRedis.execute(new org.springframework.data.redis.core.script.DefaultRedisScript<Long>(
            claim, Long.class), keys, user.getUserId().toString(), owner, id);
        if (status != 201L) throw new org.springframework.web.server.ResponseStatusException(
            org.springframework.http.HttpStatus.valueOf(status.intValue()));
        boolean done = false;
        try {
            chatbotService.validateAcceptAlarm(user, accept, isAlarmed, token);
            done = true;
            return ApiResponse.onCreateSuccess();
        } finally {
            String release = "if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end; " +
                "if ARGV[2] == 'true' then redis.call('DEL',KEYS[1]) end; return redis.call('DEL',KEYS[2])";
            Long removed = benchRedis.execute(new org.springframework.data.redis.core.script.DefaultRedisScript<Long>(
                release, Long.class), keys, owner, Boolean.toString(done));
            if (done && removed == 1L) {
                String k = benchRedis.opsForValue().get("chatbot_token:" + id);
                if (k != null) benchRedis.delete("chatbot:" + k);
                benchRedis.delete("chatbot_token:" + id);
            }
        }
    }
}
'''
        path.write_text(s)
    if v == 'C':
        path = chat/'approval/redis/ApprovalRedisRepository.java'
        s = path.read_text()
        i = s.index("        local ok = redis.call('SET'")
        j = s.index("        return {'ACQUIRED'",i)
        s = s[:i] + s[j:]
        i = s.index('        // Inline Long')
        j = s.index('    public static String proposalKey',i)
        s = s[:i] + '''        return Boolean.TRUE.equals(redisTemplate.delete(proposalKey(token)));
    }
    public void release(String token, UUID leaseOwner) {}

''' + s[j:]
        path.write_text(s)
    subprocess.run(['bash','gradlew','bootJar','--max-workers=2'],cwd=target,check=True)
    jar, = (target/'build/libs').glob('*.jar')
    jar.rename(work/(v+'.jar'))
    print('Built',v,sha,flush=True)
