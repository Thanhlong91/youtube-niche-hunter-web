// Container healthcheck: verifies Caddy is up and both services answer through
// the public port. Exercises the production Altare path (internal Host +
// public X-Forwarded-Host) and the direct-Host path used by local compose.
import http from 'node:http';

const port = Number(process.env.PORT || 8080);

const DEFAULT_LLM_HOST = 'llm.invalid';
const DEFAULT_LLM_HOST_ALT = 'llm-alt.invalid';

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

const llmHost = normalizeHost(process.env.LLM_HOST) || DEFAULT_LLM_HOST;
const llmHostAltRaw = normalizeHost(process.env.LLM_HOST_ALT);
const llmHostAlt = llmHostAltRaw && llmHostAltRaw !== llmHost ? llmHostAltRaw : '';

function check(path, headers) {
  return new Promise((resolve) => {
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        path,
        method: 'GET',
        headers,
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

function okStatus(res) {
  if (res.status !== 200) return null;
  try {
    const data = JSON.parse(res.body);
    return data && data.status === 'ok' ? data : null;
  } catch {
    return null;
  }
}

// YouTube's /health is {"status":"ok"}; FreeLLMAPI's /api/ping additionally
// carries a timestamp. Checking both identities catches a routing mix-up.
function youtubeOk(res) {
  return okStatus(res) !== null;
}

function freellmapiOk(res) {
  const data = okStatus(res);
  return data !== null && typeof data.timestamp === 'string';
}

// Altare's edge replaces Host with an internal origin host and puts the public
// hostname in X-Forwarded-Host.
const checks = [
  ['youtube/direct', '/health', { Host: 'healthcheck.invalid' }, youtubeOk],
  [
    'youtube/forwarded',
    '/health',
    { Host: 'origin.internal', 'X-Forwarded-Host': 'healthcheck.invalid' },
    youtubeOk,
  ],
  ['freellmapi/direct', '/api/ping', { Host: llmHost }, freellmapiOk],
  [
    'freellmapi/forwarded',
    '/api/ping',
    { Host: 'origin.internal', 'X-Forwarded-Host': llmHost, 'X-Forwarded-Proto': 'https' },
    freellmapiOk,
  ],
];

if (llmHostAlt) {
  checks.push(
    ['freellmapi-alt/direct', '/api/ping', { Host: llmHostAlt }, freellmapiOk],
    [
      'freellmapi-alt/forwarded',
      '/api/ping',
      { Host: 'origin.internal', 'X-Forwarded-Host': llmHostAlt, 'X-Forwarded-Proto': 'https' },
      freellmapiOk,
    ],
  );
}

const results = await Promise.all(
  checks.map(async ([name, path, headers, validate]) => {
    const res = await check(path, headers);
    return { name, status: res.status, ok: validate(res) };
  }),
);

const failed = results.filter((row) => !row.ok);
if (failed.length > 0) {
  console.error(
    '[healthcheck] ' +
      results.map((row) => `${row.name}=${row.status}/${row.ok}`).join(' '),
  );
  process.exit(1);
}
