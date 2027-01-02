// node check.mjs <blockbench checkout, built with `npm run build-web`> <file.bbmodel> [screenshot.png] [saved.bbmodel [cube to edit]]
// With saved.bbmodel the project is saved by Blockbench's own writer, after one cube was moved and enlarged if named.
// Loads the project through Blockbench's own reader and prints every cube corner, face UV and warning as JSON.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import puppeteer from 'puppeteer-core';

const [root, file, shot, saved, cube] = process.argv.slice(2);
const types = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.woff2': 'font/woff2'};
const server = http.createServer((q, r) => {
	const p = path.join(root, decodeURIComponent(new URL(q.url, 'http://x').pathname));
	const f = p.endsWith('/') ? p + 'index.html' : p;
	if (!path.resolve(f).startsWith(path.resolve(root)) || !fs.existsSync(f)) { r.writeHead(404); return r.end(); }
	r.writeHead(200, {'content-type': types[path.extname(f)] ?? 'application/octet-stream'});
	fs.createReadStream(f).pipe(r);
}).listen(0, '127.0.0.1');
await new Promise(r => server.once('listening', r));
const browser = await puppeteer.launch({executablePath: process.env.CHROME ?? '/usr/bin/google-chrome', headless: true,
	args: ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']});
let code = 0;
try {
	const page = await browser.newPage();
	await page.setViewport({width: 1400, height: 900});
	const errors = [];
	page.on('pageerror', e => errors.push(String(e)));
	await page.goto(`http://127.0.0.1:${server.address().port}/`, {waitUntil: 'load'});
	await page.waitForFunction(() => window.Codecs?.project && window.Blockbench?.setup_successful !== false && window.Formats?.free, {timeout: 60000});
	await new Promise(r => setTimeout(r, 3000));
	const startupErrors = errors.splice(0);		// offline: plugin list and web services do not load
	const result = await page.evaluate(async text => {
		const messages = [];
		const box = Blockbench.showMessageBox;
		Blockbench.showMessageBox = function (o) { messages.push(o.translateKey ?? o.title ?? o.message); return box.apply(this, arguments); };
		Codecs.project.load(JSON.parse(text), {path: 'check.bbmodel', name: 'check.bbmodel', no_file: true});
		await new Promise(r => setTimeout(r, 1500));
		scene.updateMatrixWorld(true);
		const cubes = Cube.all.map(c => {
			// quads straight from the geometry Blockbench draws: position and uv of each corner
			const pos = c.mesh.geometry.attributes.position, uv = c.mesh.geometry.attributes.uv;
			const faces = {};
			['east', 'west', 'up', 'down', 'south', 'north'].forEach((f, i) => {
				if (c.faces[f].texture === null) return;
				faces[f] = [0, 1, 2, 3].map(k => {
					const v = new THREE.Vector3().fromBufferAttribute(pos, i * 4 + k).applyMatrix4(c.mesh.matrixWorld);
					return [v.x, v.y, v.z, uv.getX(i * 4 + k), uv.getY(i * 4 + k)];
				});
			});
			return {name: c.name, parent: c.parent.name, faces};
		});
		return {version: Blockbench.version, format: Format.id, cubes, groups: Group.all.map(g => g.name), messages,
			locators: Locator.all.map(l => l.name), textures: Texture.all.map(t => ({name: t.name, w: t.width, h: t.height, error: t.error})),
			validator: Validator.errors.concat(Validator.warnings).map(w => w.message),
			resaved: Codecs.project.compile({raw: true}).elements.length};
	}, fs.readFileSync(file, 'utf8'));
	if (shot) {
		await page.evaluate(() => { Dialog.open?.hide?.(); Preview.selected.loadAnglePreset(DefaultCameraPresets[0]); unselectAllElements?.(); });
		await new Promise(r => setTimeout(r, 1000));
		await page.screenshot({path: shot});
	}
	if (saved) {
		const text = await page.evaluate(name => {
			if (name) {				// what a person does with the move and resize tools
				const c = Cube.all.find(c => c.name === name);
				if (!c) throw new Error(`no cube ${name}`);
				Undo.initEdit({elements: [c]});
				c.moveVector([0, 1, 0]);
				c.resize(1, 1, false);
				Canvas.updateView({elements: [c], element_aspects: {transform: true, geometry: true, uv: true}});
				Undo.finishEdit('check');
			}
			return Codecs.project.compile();
		}, cube);
		fs.writeFileSync(saved, text);
	}
	console.log(JSON.stringify({...result, errors, startupErrors}));
} catch (e) {
	console.error(e);
	code = 1;
} finally {
	await browser.close();
	server.close();
}
process.exit(code);
