// node desktop.mjs <blockbench program> <file.bbmodel> [--times 5] [--shot out.png] [--edit edits.json] [--save]
// Opens the file in the desktop app the way a double-click does, and prints what the app shows: corners, UVs, clips and poses.
// --edit works with the mouse and the keyboard only: {"cube": name, "y": 12.5, "copy": true, "clip": name, "bone": name, "key": 1, "value": "7.5", "paint": true}
// --save presses Ctrl+Alt+S (Save Project), --skip presses Ctrl+S and answers "Skip" when the app asks for pictures on their own.
// Either way the file itself is replaced by the one Blockbench writes. Work on a copy.
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import puppeteer from 'puppeteer-core';

const args = process.argv.slice(2);
const take = (name, plain) => { const i = args.indexOf(name); if (i < 0) return plain; return args.splice(i, 2)[1]; };
const times = Number(take('--times', 5)), shot = take('--shot'), edits = take('--edit');
const skip = args.includes('--skip'), save = skip || args.includes('--save');
const [program, file] = args.filter(a => !a.startsWith('--')).map(a => path.resolve(a));
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'blockbench-'));
const port = 20000 + Math.floor(Math.random() * 20000);
const told = ['--no-sandbox', `--remote-debugging-port=${port}`, `--user-data-dir=${home}`, file];
const app = process.platform === 'linux' && !process.env.DISPLAY
	? spawn('xvfb-run', ['-a', '-s', '-screen 0 1700x1050x24', program, ...told], {detached: true, stdio: 'ignore'})
	: spawn(program, told, {detached: process.platform !== 'win32', stdio: 'ignore'});
const stop = () => { try { process.platform === 'win32' ? app.kill() : process.kill(-app.pid); } catch {} };
for (const s of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(s, () => { stop(); process.exit(1); });		// never leave the app running
const wait = ms => new Promise(r => setTimeout(r, ms));
let browser, code = 0;
try {
	for (let i = 0; i < 80 && !browser; i++) {
		await wait(500);
		browser = await puppeteer.connect({browserURL: `http://127.0.0.1:${port}`, defaultViewport: null}).catch(() => null);
	}
	if (!browser) throw new Error('the app did not start');
	let page;
	for (let i = 0; i < 40 && !page; i++) {
		page = (await browser.pages()).find(p => p.url().includes('index.html'));
		await wait(250);
	}
	const errors = [];
	await page.waitForFunction(() => window.Project && Cube.all.length, {timeout: 40000});
	page.on('pageerror', e => errors.push(e?.stack ?? String(e)));
	await wait(4000);
	const startupErrors = errors.splice(0);		// offline the app misses its own web services, whatever file is open

	const middle = async (find, ...told) => {
		const h = await page.evaluateHandle(find, ...told);
		const e = h.asElement();
		if (!e) throw new Error(`not on the screen: ${find} ${told}`);
		await e.evaluate(x => x.scrollIntoView({block: 'center'}));
		await wait(150);
		const b = await e.boundingBox();
		return [b.x + b.width / 2, b.y + b.height / 2];
	};
	const click = async (find, ...told) => { await page.mouse.click(...await middle(find, ...told)); await wait(400); };
	const type = async text => {
		if (!await page.evaluate(() => document.activeElement?.isContentEditable || /INPUT|TEXTAREA/.test(document.activeElement?.tagName))) throw new Error('no field to type into');
		await page.keyboard.down('Control'); await page.keyboard.press('a'); await page.keyboard.up('Control');
		await page.keyboard.type(String(text));
		await page.keyboard.press('Enter');
		await wait(300);
	};
	const mode = m => click(m => [...document.querySelectorAll('#mode_selector > li')].find(e => e.textContent.trim().endsWith(m)), m);
	const entry = (kind, name) => click((kind, name) => {
		const o = (kind === 'cube' ? Cube : Group).all.find(x => x.name === name);
		o.showInOutliner();
		return document.getElementById(o.uuid)?.querySelector('.outliner_object');
	}, kind, name);
	const done = [];
	if (edits) {
		const e = JSON.parse(fs.readFileSync(edits, 'utf8'));
		if (e.cube) {
			await entry('cube', e.cube);
			if ('y' in e) {
				await page.mouse.click(...await middle(() => document.querySelector('[toolbar_item="slider_pos_y"] .nslide')));
				await wait(300);
				await type(e.y);
			}
			if (e.copy) {
				await page.keyboard.down('Control'); await page.keyboard.press('d'); await page.keyboard.up('Control');
				await wait(500);
			}
			done.push(await page.evaluate(() => Cube.selected.map(c => [c.name, c.from])));
		}
		if (e.clip) {
			await mode('Animate');
			await click(n => { const a = Animation.all.find(a => a.name === n); return document.querySelector(`#animations_list [anim_id="${a.uuid}"]`); }, e.clip);
			await entry('group', e.bone);
			await click((n, i) => {
				const k = Animation.selected.getBoneAnimator(Group.all.find(g => g.name === n)).rotation[i];
				return document.getElementById(k.uuid);
			}, e.bone, e.key);
			await click(() => document.querySelector('#panel_keyframe .keyframe_input'));
			await type(e.value);
			done.push(await page.evaluate(() => Timeline.selected.map(k => [k.animator.name, k.channel, k.time, k.data_points[0].x])));
			if (shot) await page.screenshot({path: shot.replace(/(\.\w+)$/, '-animate$1')});
		}
		if (e.paint) {
			await mode('Paint');
			await click(() => document.querySelector('[toolbar_item="brush_tool"]'));
			const before = await page.evaluate(() => Texture.all[0].getBase64());
			const [x, y] = await middle(() => Preview.selected.canvas);
			await page.mouse.move(x, y - 60);
			await page.mouse.down();
			await page.mouse.move(x + 8, y - 60, {steps: 4});
			await page.mouse.up();
			await wait(500);
			done.push({painted: before !== await page.evaluate(() => Texture.all[0].getBase64())});
		}
		await mode('Edit');
	}
	if (save) {
		const was = fs.statSync(file).mtimeMs;
		await page.keyboard.down('Control');
		if (!skip) await page.keyboard.down('Alt');
		await page.keyboard.press('s');
		if (!skip) await page.keyboard.up('Alt');
		await page.keyboard.up('Control');
		if (skip) {
			await wait(800);
			await click(() => [...document.querySelectorAll('dialog button, .dialog button')].find(b => b.textContent.trim() === 'Skip'));
		}
		for (let i = 0; i < 40 && fs.statSync(file).mtimeMs === was; i++) await wait(250);
		if (fs.statSync(file).mtimeMs === was) throw new Error('saving wrote nothing');
		await wait(500);
	}
	if (shot) await page.screenshot({path: shot});
	const seen = await page.evaluate(n => {
		const now = () => { scene.updateMatrixWorld(true); return Object.fromEntries(Group.all.map(g => [g.name, [...g.mesh.matrixWorld.elements]])); };
		scene.updateMatrixWorld(true);
		const cubes = Cube.all.map(c => {
			const pos = c.mesh.geometry.attributes.position, uv = c.mesh.geometry.attributes.uv, faces = {};
			['east', 'west', 'up', 'down', 'south', 'north'].forEach((f, i) => {
				if (c.faces[f].texture === null) return;
				faces[f] = [0, 1, 2, 3].map(k => {
					const v = new THREE.Vector3().fromBufferAttribute(pos, i * 4 + k).applyMatrix4(c.mesh.matrixWorld);
					return [v.x, v.y, v.z, uv.getX(i * 4 + k), uv.getY(i * 4 + k)];
				});
			});
			return {name: c.name, parent: c.parent.name, faces};
		});
		const out = {version: Blockbench.version, desktop: isApp, format: Format.id, saved: Project.saved, cubes, groups: Group.all.map(g => g.name), messages: [], rest: now(), clips: {},
			meshes: Mesh.all.map(m => m.name), locators: Locator.all.map(l => l.name), textures: Texture.all.map(t => ({name: t.name, w: t.width, h: t.height, error: t.error})),
			validator: Validator.errors.concat(Validator.warnings).map(w => w.message), dialog: Dialog.open?.id};
		if (!n || !Animation.all.length) return out;
		Modes.options.animate.select();
		for (const a of Animation.all) {
			a.select();
			out.clips[a.name] = {length: a.length, loop: a.loop, events: (a.animators.effects?.timeline ?? []).map(k => [k.time, k.data_points[0].script]),
				keys: Object.values(a.animators).reduce((s, x) => s + x.keyframes.length, 0),
				poses: [...Array(n).keys()].map(i => { const t = a.length * (i + 0.37) / n; Timeline.setTime(t); Animator.preview(); return [Timeline.time, now()]; })};
		}
		return out;
	}, times);
	console.log(JSON.stringify({...seen, errors, startupErrors, done}));
} catch (e) {
	console.error(e);
	if (shot) await (await browser?.pages())?.[0]?.screenshot({path: shot}).catch(() => {});
	code = 1;
} finally {
	await browser?.close().catch(() => {});
	stop();
	await wait(300);
	fs.rmSync(home, {recursive: true, force: true});
}
process.exit(code);
