"""Local OCR benchmark with generated, non-personal screens; no browser, model or network needed."""
from PIL import Image,ImageDraw,ImageFont
import argparse, io, time, json, re, statistics
from jarvis_hub import screen
F='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
M='/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'
def create(name,groups, size=(1600,900), background='#f8fafc'):
    im=Image.new('RGB',size,background);d=ImageDraw.Draw(im)
    for bounds,bg,fg,lines,fs,mono in groups:
        x,y,w,h=bounds;d.rectangle((x,y,x+w,y+h),fill=bg)
        font=ImageFont.truetype(M if mono else F,fs)
        for i,txt in enumerate(lines):
            d.text((x+20,y+18+i*(fs+12)),txt,font=font,fill=fg)
    b=io.BytesIO();im.save(b,'PNG');return b.getvalue()
def g(x,y,w,h,lines,fs=22,bg='#fff',fg='#132138',mono=False):
    return ((x,y,w,h),bg,fg,lines,fs,mono)
cases=[
('java_dark', [g(0,0,1600,900,['Java source - Main.java','public class Main {','    public static void main(String[] args) {','        int[] values = {2, 4, 8};','        System.out.println(values[1]);','    }','}'],19,'#171b25','#edf2f7',True)], ['public class Main','values[1]','System.out.println','int[] values']),
('network', [g(0,0,1600,900,['Computer Networks','TCP uses connection-oriented reliable delivery.','UDP sends datagrams without establishing a connection.','DNS maps domain names to IP addresses.','HTTPS commonly uses port 443.'],20)], ['TCP','UDP','DNS','port 443']),
('stats', [g(0,0,1600,900,['Statistics practice notes','Sample: 4, 8, 10, 18','Mean = 10','Median = 9','Variance = sum((x - mean)^2) / n'],20)], ['Sample: 4, 8, 10, 18','Mean = 10','Median = 9','Variance']),
('physics_dark', [g(0,0,1600,900,['Physics revision','Newton second law: F = m * a','Kinetic energy = (1/2) * m * v^2','Mass = 5 kg; acceleration = 3 m/s^2'],20,'#111827','#fafafa')], ['F = m','Kinetic energy','Mass = 5 kg','acceleration = 3']),
('terminal', [g(0,0,1600,900,['dev@workstation:~$ npm start','Error: listen EADDRINUSE: address already in use 127.0.0.1:8765','at Server.setupListenHandle (node:net:1898:16)','Run a port diagnostic before restarting.'],17,'#101318','#e5e7eb',True)], ['EADDRINUSE','127.0.0.1:8765','Server.setupListenHandle','port diagnostic']),
('mixed_two_columns', [g(0,0,800,900,['Algorithms notes','Binary search halves the search interval.','Time complexity is O(log n).','A queue follows FIFO order.'],18),g(810,0,790,900,['Code editor - example.py','def total(values):','    return sum(values)','print(total([2, 4, 6]))'],18,'#171b25','#f0f3f7',True)],['Binary search','O(log n)','FIFO','def total','return sum(values)','print(total']),
('small_error', [g(0,0,820,150,['Error 403: Forbidden','Request rejected by local server'],17)], ['Error 403','Forbidden','Request rejected']),
('numeric_table', [g(0,0,700,250,['Metric     Jan     Feb','Revenue    120     180','Expenses    80     100','Profit      40      80'],19,'#fff','#111',True)], ['Metric','Revenue','Expenses','Profit','180','100']),
('aptitude', [g(0,0,1600,900,['Aptitude practice notes','A cyclist travels 60 km in 3 hours.','Speed = distance / time','Average speed is 20 km/h.'],19)],['60 km','3 hours','distance / time','20 km/h']),
('logical', [g(0,0,1600,900,['Logical reasoning practice','All squares are rectangles.','Some rectangles are blue.','The second statement does not imply all squares are blue.'],19)],['All squares','rectangles','Some rectangles','does not imply']),
('dsa', [g(0,0,1600,900,['Data structures and algorithms','Queue: first in, first out (FIFO).','Stack: last in, first out (LIFO).','Binary search has logarithmic time complexity.'],19)],['FIFO','LIFO','Binary search','logarithmic']),
('science', [g(0,0,1600,900,['Science revision','Photosynthesis converts light energy into chemical energy.','Chlorophyll absorbs light in plant cells.','Water and carbon dioxide are reactants.'],19)],['Photosynthesis','chemical energy','Chlorophyll','carbon dioxide']),
('short_numeric', [g(0,0,700,150,['(12 + 8) / 4 = ?'],24)],['12','8','4','?']),
('dense', [g(0,0,1600,900,['Computer science learning notes']+[f'{i:02d}. Network protocol example: TCP sequence number {i*13}; UDP datagram; timeout {i*3} ms.' for i in range(1,29)],14)],['TCP sequence number 13','timeout 84 ms','UDP datagram','Computer science learning notes']),
]
def score(text, expected):
    n=lambda t: re.sub(r'\s+',' ',t).lower()
    return sum(n(x) in n(text) for x in expected)
def run(reader=screen.read_text, readable=screen.readable):
    results = []
    for name, groups, expected in cases:
        image = create(name, groups)
        start = time.monotonic()
        out, confidence = reader(image)
        results.append(dict(name=name, seconds=round(time.monotonic() - start, 3),
                            confidence=round(confidence, 1), checks=score(out, expected),
                            total=len(expected), text_path=readable(out, confidence)))
    return results


def summarize(engine, rows):
    times = sorted(r["seconds"] for r in rows)
    checks = sum(r["checks"] for r in rows)
    total = sum(r["total"] for r in rows)
    return {
        "engine": engine,
        "cases": len(rows),
        "checks_passed": checks,
        "checks_total": total,
        "check_rate": round(checks / total, 4) if total else 0.0,
        "readable_cases": sum(1 for r in rows if r["text_path"]),
        "mean_seconds": round(statistics.mean(times), 3) if times else None,
        "p50_seconds": round(times[len(times) // 2], 3) if times else None,
        "max_seconds": round(max(times), 3) if times else None,
        "results": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["tesseract", "paddle"], default=None,
                        help="single engine; defaults to environment or auto")
    parser.add_argument("--compare", action="store_true",
                        help="compare tesseract and PaddleOCR with cold caches")
    parser.add_argument("--out", help="write the structured benchmark JSON here")
    args = parser.parse_args()
    if args.compare:
        payload = {"benchmark": "screen_ocr", "cache": "cleared before each engine", "engines": []}
        report = {}
        for engine in ("tesseract", "paddle"):
            if engine == "paddle" and not screen.paddle_available():
                payload["engines"].append({"engine": "paddle", "status": "unavailable",
                                           "reason": "set JARVIS_HUB_PADDLEOCR_PYTHON or install paddleocr"})
                report["paddle"] = payload["engines"][-1]
                continue
            screen.OCR_ENGINE = engine
            screen._ocr_cache.clear()
            rows = run()
            payload["engines"].append({"engine": engine, "status": "ran", **{k: v for k, v in summarize(engine, rows).items() if k != "results"}})
            report[engine] = summarize(engine, rows)
        payload["raw"] = report
        if args.out:
            from pathlib import Path
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(payload, indent=1))
        print(json.dumps({k: v for k, v in payload.items() if k != "raw"}, indent=2))
    else:
        if args.engine:
            screen.OCR_ENGINE = args.engine
        rows = run()
        summary = summarize(screen.OCR_ENGINE, rows)
        if args.out:
            from pathlib import Path
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(summary, indent=1))
        print(json.dumps(rows if not args.out else summary, indent=2))
