"""Load a throwaway copy of the offline build in Chrome. No phone or external URLs."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

CHECK = r"""<script>
(() => {
  const find = (s) => document.querySelector(s);
  function expect(ok) { if (!ok) throw Error("preview check"); }
  function shown() { return [...document.querySelectorAll('#entries summary code')].map(n => n.textContent); }
  const input = find('input[type=search]');
  const query = value => { input.value = value; input.dispatchEvent(new Event('input')); };
  expect(shown().length === 32);
  const snapshot = JSON.parse(find('#data').textContent).summary;
  const incident = find('#incident');
  const detail = find('#retestDetail');
  expect(snapshot && !find('#retest').hidden && detail.hidden);
  const attempts = [...document.querySelectorAll('#attempts article')];
  expect(attempts.length === snapshot.attempts.length && attempts.length >= 4);
  expect(find('#adapterNote').textContent.includes('不同的队列任务'));
  expect(snapshot.compared.join(',') === '完整首轮,末次补测');
  expect(attempts[2].textContent.includes('2 / 11') && attempts[3].textContent.includes('11 / 11'));
  expect(attempts[0].textContent.includes('11 / 11') && attempts[1].textContent.includes('2 / 11'));
  snapshot.attempts.forEach((a,i) => {
    expect(attempts[i].textContent.includes(a.note));
    expect(attempts[i].textContent.includes('退出码 ' + a.exit));
  });
  expect(incident.textContent.includes('失败') && incident.textContent.includes('旧标记'));
  expect(snapshot.incident && find('#incident p').textContent === snapshot.incident);
  expect(incident.getBoundingClientRect().height > 0);
  const buttons = [...document.querySelectorAll('#retestSteps button')];
  expect(buttons.length === 11);
  find('#toggleRetest').click();
  expect(!detail.hidden && find('#retestDetail code').textContent === 'L07');
  for (const [index,button] of buttons.entries()) {
    const id = 'L' + String(index+1).padStart(2,'0');
    const item = snapshot.cases.find(row => row.id === id);
    expect(button.textContent === id && item);
    button.click();
    expect(button.getAttribute('aria-pressed') === 'true');
    expect(find('#retestDetail code').textContent === id);
    expect(find('#retestDetail h3').textContent === item.label);
    expect(detail.textContent.includes(item.scope) && item.scope.includes('跨任务'));
    const status = {verified:'已验证',blocked:'受阻',failed:'失败'}[item.status];
    expect(find('#retestDetail .badge').textContent === status);
    const parts = selector => [...detail.querySelectorAll(selector)].map(n => n.textContent);
    expect(JSON.stringify(parts('li')) === JSON.stringify(item.steps));
    expect(JSON.stringify(parts('dd')) === JSON.stringify([item.expected,item.actual,item.evidence]));
    expect(detail.getBoundingClientRect().height > 0 && incident.getBoundingClientRect().height > 0);
    expect(document.documentElement.scrollWidth <= innerWidth + 1);
  }
  find('#toggleRetest').click();
  expect(detail.hidden && incident.getBoundingClientRect().height > 0);
  expect(!find('#review').hidden);
  find('#reviewTabs button:first-child').click();
  expect(document.querySelectorAll('#reviewList .line').length === 26);
  find('#reviewTabs [data-filter="blocked"]').click();
  expect(find('#reviewList').textContent.includes('F0014'));
  find('#reviewTabs [data-filter="verified"]').click();
  expect(find('#reviewList').textContent.includes('F0005') && !find('#reviewList').textContent.includes('F0014'));
  find('#reviewList button').click();
  expect(shown().join() === 'F0005' && find('#entries details').open);
  query('');
  find('#gaps').click();
  expect(shown().length === 26);
  query('添加克隆');
  expect(shown().join(',') === 'F0005,F0009');
  find('#entries summary').click();
  expect(find('#entries details').open && find('#entries .detail').textContent.includes('frame-0002'));
  expect(!find('#entries a'));
  query('F0007');
  expect(shown().join() === 'F0007');
  query('F0028');
  expect(!shown().length && find('#save').disabled);
  find('#all').click();
  expect(shown().join() === 'F0028' && !find('#save').disabled);
  expect(find('#entries .detail').textContent.includes('frame-0038'));
  query('');
  expect(shown().length === 32);
  expect(document.querySelectorAll('#tiles button').length === 44);
  find('#tiles button:first-child').click();
  expect(find('#frameInfo').textContent.includes('过程帧'));
  find('#tiles button:last-child').click();
  expect(find('#frameInfo').textContent.includes('F0033'));
  find('#frameInfo button').click();
  expect(shown().join() === 'F0033' && find('#entries details').open);
  find('#blocked').click();
  expect(document.querySelectorAll('#results details').length === 43);
  expect(find('#results h3').textContent.includes('已验证 0 / 11'));
  expect(find('#results').textContent.includes('原 32 个入口本轮执行 0 个'));
  find('#show-gap').click();
  expect(find('#case-L01').open);
  expect(find('#case-L10').textContent.includes('未执行'));
  find('#reset').click();
  expect(!find('#results details'));
  expect(document.documentElement.scrollWidth <= innerWidth + 1);
  document.body.dataset.smoke = 'ok';
})();
</script>"""


class Result(HTMLParser):
    passed = False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.passed = dict(attrs).get("data-smoke") == "ok"


def smoke(path):
    chrome = next((shutil.which(name) for name in ('google-chrome', 'chromium', 'chromium-browser')
                   if shutil.which(name)), None)
    if not chrome:
        raise SystemExit("Chrome required for preview verification")
    html = path.read_text(encoding="utf-8")
    with TemporaryDirectory() as tmp:
        test = Path(tmp) / "test.html"
        test.write_text(html.replace("</body>", CHECK + "</body>"), encoding="utf-8")
        for width in (390, 1280):
            result = subprocess.run([
                chrome, "--headless", "--disable-gpu", "--disable-background-networking",
                "--no-first-run", "--no-default-browser-check", "--disable-sync",
                f"--user-data-dir={tmp}/profile-{width}", f"--window-size={width},920",
                "--dump-dom", test.as_uri()
            ], capture_output=True, timeout=45, check=True)
            parser = Result()
            parser.feed(result.stdout.decode())
            if not parser.passed:
                raise SystemExit(f"Chrome interaction check failed at {width}px")
            print(f"Chrome {width}px OK: 11 retest steps, failure notice, 32 entries, 26 gaps, two add paths, F0007, F0028, 44 frames, 43 blocked cases")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]))
