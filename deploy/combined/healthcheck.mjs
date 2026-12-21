// Container healthcheck: verifies Caddy is up and both services answer through
// the public port (Host-based routing included). Run by Docker HEALTHCHECK.
import http from 'node:http';

const port = Number(process.env.PORT || 8080);

// Mirror normalize_host() in entrypoint.sh. Docker runs HEALTHCHECK with the
// container's configured env (not the entrypoint's normalised exports), so
// LLM_HOST may still carry a scheme, path, port or trailing dot here.
function normalizeHost(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/^[a-z][a-z0-9+.-]*:\/\//, '')
    .replace(/\/.*$/, '')
    .replace(/\.$/, '')
    .replace(/:[0-9]*$/, '')
    .replace(/\.$/, '');
}

const llmHost = normalizeHost(process.env.LLM_HOST) || 'llm.invalid';

function check(path, host) {
  return new Promise((resolve) => {
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        path,
        method: 'GET',
        headers: { Host: host },
        timeout: 4000,
      },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          if (body.length < 4096) body += chunk;
        });
        res.on('end', () => resolve({ status: res.statusCode || 0, body }));
      },
    );
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', () => resolve({ status: 0, body: '' }));
    req.end();
  });
}

function okStatus(body) {
  try {
    const data = JSON.parse(body);
    return data && data.status === 'ok' ? data : null;
  } catch {
    return null;
  }
}

// YouTube's /health is {"status":"ok"}; FreeLLMAPI's /api/ping additionally
// carries a timestamp. Checking both identities catches a Host-routing mix-up.
const youtube = await check('/health', 'healthcheck.invalid');
const freellmapi = await check('/api/ping', llmHost);
const youtubeOk = youtube.status === 200 && okStatus(youtube.body) !== null;
const freellmapiData = freellmapi.status === 200 ? okStatus(freellmapi.body) : null;
const freellmapiOk = freellmapiData !== null && typeof freellmapiData.timestamp === 'string';

if (!youtubeOk || !freellmapiOk) {
  console.error(
    `[healthcheck] youtube=${youtube.status}/${youtubeOk} freellmapi=${freellmapi.status}/${freellmapiOk}`,
  );
  process.exit(1);
}
