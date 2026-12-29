"""TCP relay that holds everything back for 150 to 600 ms, in order."""
import asyncio, random, time
async def pump(r, w):
    q = asyncio.Queue()
    async def out():
        while True:
            at, d = await q.get()
            await asyncio.sleep(max(0, at - time.monotonic()))
            if not d: w.close(); return
            w.write(d); await w.drain()
    t = asyncio.create_task(out()); hold = .3
    try:
        while d := await r.read(65536):
            if random.random() < .1: hold = random.uniform(.15, .6)
            q.put_nowait((time.monotonic() + hold, d))
    except OSError: pass
    q.put_nowait((0, b"")); 
    try: await t
    except OSError: pass
async def link(r, w):
    a, b = await asyncio.open_connection("127.0.0.1", 25599)
    await asyncio.gather(pump(r, b), pump(a, w))
async def main():
    async with await asyncio.start_server(link, "127.0.0.1", 25600) as s: await s.serve_forever()
asyncio.run(main())
