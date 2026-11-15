// 야생 학습 말판 로컬 서버 — 의존성 없음. 사용: node server.js [포트]
const http = require('http');
const fs = require('fs');
const path = require('path');

const PORT = Number(process.argv[2]) || 4177;
const SPOTS = ['지도', '옵션', '가설', '액션', '관찰', '해석'];
const ALIAS = { map: '지도', option: '옵션', hypothesis: '가설', action: '액션', observe: '관찰', interpret: '해석', 액: '액션', 관: '관찰', 해: '해석' };
const state = { pos: '지도', note: '', trail: [] };
const clients = new Set();

function send(res, code, body, type = 'application/json; charset=utf-8') {
  res.writeHead(code, { 'Content-Type': type });
  res.end(Buffer.isBuffer(body) || typeof body === 'string' ? body : JSON.stringify(body));
}
function broadcast() {
  const msg = `data: ${JSON.stringify(state)}\n\n`;
  for (const c of clients) c.write(msg);
}

http.createServer((req, res) => {
  const url = req.url.split('?')[0];
  if (req.method === 'GET' && url === '/') {
    return send(res, 200, fs.readFileSync(path.join(__dirname, 'index.html')), 'text/html; charset=utf-8');
  }
  if (req.method === 'GET' && url === '/api/state') return send(res, 200, state);
  if (req.method === 'GET' && url === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    res.write(`data: ${JSON.stringify(state)}\n\n`);
    clients.add(res);
    req.on('close', () => clients.delete(res));
    return;
  }
  if (req.method === 'POST' && url === '/api/state') {
    // 다른 웹페이지가 몰래 조작하지 못하도록 JSON 요청만 받는다(브라우저는 사전 요청을 보내고 CORS 로 막힌다).
    if (!(req.headers['content-type'] || '').startsWith('application/json')) {
      return send(res, 415, { error: 'Content-Type: application/json 필요' });
    }
    let raw = '';
    req.on('data', (d) => { raw += d; if (raw.length > 1e5) req.destroy(); });
    req.on('end', () => {
      let b;
      try { b = JSON.parse(raw || '{}'); } catch { return send(res, 400, { error: 'JSON 파싱 실패' }); }
      if (b.pos !== undefined) {
        const pos = ALIAS[b.pos] || b.pos; // Windows 셸은 curl 인자의 한글을 깨뜨리므로 영문 별칭도 받는다
        if (!SPOTS.includes(pos)) return send(res, 400, { error: `pos 는 ${SPOTS.join('/')} (또는 ${Object.keys(ALIAS).join('/')}) 중 하나` });
        if (pos !== state.pos) state.trail = [...state.trail, state.pos].slice(-12);
        state.pos = pos;
      }
      if (typeof b.note === 'string') state.note = b.note;
      broadcast();
      send(res, 200, state);
    });
    return;
  }
  send(res, 404, { error: 'not found' });
}).listen(PORT, '127.0.0.1', () => console.log(`말판: http://127.0.0.1:${PORT}`));
