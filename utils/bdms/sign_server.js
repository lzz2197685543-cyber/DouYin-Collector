// sign_server.js —— 常驻签名进程
//
// 为什么不是"每次签名 spawn 一次 node"：node 启动约 80~120ms，PyExecJS 还要先把
// 37 万字符的 JS 读进内存再编译，一次签名妥妥 1 秒以上。抓一个博主上千条视频就是
// 上千次，光这一项就能耗掉半小时。
//
// 协议极简：stdin 一行一个 JSON 请求，stdout 一行一个 JSON 响应。
//   -> {"url": "https://www.douyin.com/aweme/v1/web/aweme/post/?..."}
//   <- {"ok": true, "a_bogus": "x6-bvz...", "ms": 3}
//
// 注意：BDMS 自己会往 console.log 吐东西（原包里有 requestAnimationFrame 的调试输出），
// 所以这里把 console 全部改写到 stderr —— **stdout 只留给协议行**，Python 侧才能
// 直接按行 json.loads。

const readline = require('readline');
const path = require('path');

// 接管输出：BDMS 的 noise 走 stderr，stdout 保持纯净
const write = process.stdout.write.bind(process.stdout);
const noise = (...args) => {
    try {
        process.stderr.write(args.map((a) => String(a)).join(' ') + '\n');
    } catch (_) { /* stderr 断了也不能崩 */ }
};
console.log = noise;
console.info = noise;
console.warn = noise;
console.debug = noise;

let get_ab;
try {
    ({ get_ab } = require(path.join(__dirname, 'bdms.js')));
} catch (err) {
    write(JSON.stringify({ ok: false, error: 'load bdms failed: ' + String(err && err.stack || err) }) + '\n');
    process.exit(1);
}

function reply(obj) {
    write(JSON.stringify(obj) + '\n');
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });

rl.on('line', (line) => {
    line = line.trim();
    if (!line) return;
    let req;
    try {
        req = JSON.parse(line);
    } catch (err) {
        reply({ ok: false, error: 'bad request json' });
        return;
    }
    if (req.action === 'ping') {
        reply({ ok: true, pong: true, pid: process.pid });
        return;
    }
    if (!req.url) {
        reply({ ok: false, error: 'missing url' });
        return;
    }
    const t0 = Date.now();
    try {
        const value = get_ab(req.url, req.uifid || '');
        if (typeof value !== 'string' || value.length === 0) {
            reply({ ok: false, error: 'empty a_bogus' });
            return;
        }
        reply({ ok: true, a_bogus: value, ms: Date.now() - t0 });
    } catch (err) {
        reply({ ok: false, error: String((err && err.stack) || err) });
    }
});

rl.on('close', () => process.exit(0));
