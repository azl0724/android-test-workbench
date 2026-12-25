"""Smoke-test the shipped archive from outside the checkout, without a device."""
from hashlib import sha256
from contextlib import contextmanager
from html.parser import HTMLParser
import json
import time
from urllib.request import Request
import os
from pathlib import Path
import selectors
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from package_console import APK, ARCHIVE, NAME, ROOT, git


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.ready = self.steps = False
        self.rows = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.ids.add(attributes.get("id"))
        if tag == "body":
            self.ready = attributes.get("data-ready") == "true"
        if tag == "tbody":
            self.steps = attributes.get("id") == "steps"
        if tag == "tr" and self.steps:
            self.rows += 1

    def handle_endtag(self, tag):
        if tag == "tbody":
            self.steps = False


def check_page(tmp):
    url = "http://127.0.0.1:18765/"
    with urlopen(url + "api/tasks", timeout=5) as response:
        if json.load(response)["tasks"] != []:
            raise SystemExit("Expected an empty task list")
    result = subprocess.check_output([
        "google-chrome", "--headless", "--no-sandbox", "--disable-gpu",
        "--no-first-run", "--disable-background-networking", "--disable-sync",
        f"--user-data-dir={tmp}/chrome", "--virtual-time-budget=3000",
        "--dump-dom", url,
    ], timeout=45)
    page = Page()
    page.feed(result.decode())
    required = {"pairScope", "pairCapture", "review", "reviewStatus", "start", "history", "steps", "detail", "retry",
                "pairedMode", "exploreMode", "package", "exploreScope", "exploreCapture", "exploreStart", "stop", "stats"}
    if not page.ready or page.rows != 11 or not required <= page.ids:
        raise SystemExit(f"Console ready={page.ready}, steps={page.rows}, missing={required - page.ids}")
    print("Chrome rendered the empty queue and 11 steps")


def click_through(tmp, root, only):
    """Use real ChromeDriver against the extracted build, without ADB or an enrollment."""
    def call(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request('http://127.0.0.1:18766' + path, data, {'Content-Type':'application/json'})
        with urlopen(req, timeout=20) as response:
            return json.load(response)['value']

    def wait(predicate):
        for _ in range(80):
            if predicate():
                return
            time.sleep(.2)
        raise AssertionError('Browser expectation was not met')

    def ready():
        try:
            return call('/status')['ready']
        except OSError:
            return False

    driver = subprocess.Popen(['chromedriver', '--port=18766'], stdout=subprocess.DEVNULL)
    try:
        wait(ready)
        options = {'args':['--headless', '--no-sandbox', '--disable-gpu', '--disable-sync',
                           '--disable-background-networking', '--window-size=1360,1060',
                           '--user-data-dir='+str(tmp/'clicks')]}
        options['prefs'] = {'download.default_directory': str(tmp.resolve()),
                            'download.prompt_for_download': False}
        caps = {'browserName':'chrome', 'goog:chromeOptions':options}
        sid = call('/session', {'capabilities':{'alwaysMatch':caps}})['sessionId']
        base = '/session/'+sid

        def test(script):
            return call(base+'/execute/sync', {'script':'return '+script, 'args':[]})

        def element(selector):
            by = call(base+'/element', {'using':'css selector', 'value':selector})
            return base+'/element/'+by['element-6066-11e4-a52e-4f735466cecf']

        def click(selector):
            call(element(selector)+'/click', {})

        def observe_posts():
            test("""(() => {
                // A later observer on the same page must not count each POST twice.
                const send = window.originalFetch ??= window.fetch.bind(window)
                window.posts = []
                window.exploreParents = []
                window.fetch = (path, options) => {
                    if (options?.method === 'POST') window.posts.push([path, options.body ?? null])
                    if (path === '/api/explore') window.exploreParents.push(options.headers['X-Explore-Previous'] ?? null)
                    return send(path, options)
                }
            })()""")

        try:
            call(base+'/url', {'url':'http://127.0.0.1:18765/'})
            wait(lambda: test('document.body.dataset.ready === "true"'))
            assert test('!document.querySelector("#start").disabled')
            assert test('document.querySelector("#start").innerText === "开始配对测试"')
            assert test('document.querySelectorAll("#history button").length === 0')
            assert test('!document.querySelector("#consent, #scope, #deputyConsent")')
            assert test('document.querySelectorAll("#pairedForm input").length === 0')
            assert test('!document.querySelector("#pairedForm").innerText.match(/DeepSeek|复核|付费/i)')
            assert test('document.querySelector("#review").hidden')
            observe_posts()
            click('#start')
            wait(lambda: test('document.querySelector("#state").dataset.s === "blocked"'))
            assert test('document.querySelectorAll("#history button").length === 1')
            assert test('document.querySelectorAll("#exports a").length >= 4')
            wait(lambda: test('document.querySelector("#reviewStatus").innerText.includes("复核受阻")'))
            assert test('!document.querySelector("#review").hidden')
            # Even when the test double has already returned, the second click
            # of the same pointer gesture cannot create another paid review.
            wait(lambda: test('!document.querySelector("#start").disabled'))
            test('document.querySelector("#start").dispatchEvent(new MouseEvent("click",{detail:2}))')
            assert test('window.posts') == [['/api/start', None]]
            task, = (root/'clone-v1').glob('*/task.json')
            receipt = task.parent/'deputy.json'
            modified = receipt.stat().st_mtime_ns
            call(base+'/refresh', {})
            wait(lambda: test('!!document.querySelector("#exports a[target]")'))
            console_window = call(base+'/window')
            click('#exports a[target]')
            wait(lambda: len(call(base+'/window/handles')) == 2)
            other = next(w for w in call(base+'/window/handles') if w != console_window)
            call(base+'/window', {'handle':other})
            wait(lambda: test('document.querySelectorAll("article").length === 11'))
            assert test('document.body.innerText.includes("缺少原工作台设备绑定")')
            record = json.loads(task.read_bytes())
            assert record['origin'] == 'console'
            assert record['exit_code'] == 2 and not (task.parent/'first').exists()
            assert all((task.parent/f).is_file() for f in ('features.xlsx','report.html','cases.json'))
            assert json.loads((task.parent/'deputy-consent.json').read_bytes()) == {
                'key': task.parent.name, 'submission_sha256': record['submission_sha256'],
                'review': 'codex-deputy-v1', 'source': 'paired-default',
            }
            assert receipt.stat().st_mtime_ns == modified
            review = json.loads(receipt.read_bytes())
            assert review['status'] == 'blocked' and review['http_status'] is None
            assert review['error'] == '离线自检，未读取模型配置或发送请求'
            print("Chrome started with no paired checkbox and used automatic review. Offline transport. No configuration lookup or request.")
            print("Chrome clicked start, observed one blocked task, refreshed, opened all 11 report rows.")
            call(base+'/window', {'handle':console_window})
            click('#exploreMode')
            assert test('document.querySelector("#start").disabled')
            assert test('!document.querySelector("input[type=checkbox], #exploreConsent, dialog, [role=dialog]")')
            assert test('document.querySelector("#review").hidden && !document.querySelector("#package").value')
            assert test('document.querySelectorAll("#history button").length === 0')
            assert test('document.querySelector("#exploreStart").disabled')
            observe_posts()
            package = 'org.example.offline'
            call(element('#package')+'/value', {'text':'org'})
            assert test('document.querySelector("#exploreStart").disabled')
            call(element('#package')+'/value', {'text':'.example.offline'})
            assert test('!document.querySelector("#exploreStart").disabled')
            click('#pairedMode')
            click('#exploreMode')
            assert test('document.querySelector("#package").value') == package
            assert test('!document.querySelector("#exploreStart").disabled')
            assert test('window.posts') == []
            click('#exploreStart')
            wait(lambda: test('document.querySelector("#state").dataset.s === "blocked"'))
            assert test('document.querySelector("#issue").innerText.includes("缺少原工作台设备绑定")')
            assert test('document.querySelector("#target").textContent') == package
            wait(lambda: test('!document.querySelector("#runSummary").hidden'))
            click('#runSummary summary')
            click('#downloadSummary')
            summary = tmp/'run-summary.json'
            wait(summary.is_file)
            data = summary.read_text(encoding='utf-8')
            assert package not in data and json.loads(data)['任务']['模式'] == '通用探索'
            click('#runSummary summary')
            wait(lambda: test('!document.querySelector("#exploreStart").disabled'))
            assert test('document.querySelector("#exploreStart").textContent === "查看已提交的探索"')
            test('document.querySelector("#exploreStart").dispatchEvent(new MouseEvent("click",{detail:2}))')
            # A separate click after the worker exited is still the same input.
            click('#exploreStart')
            (path, body), = test('window.posts')
            assert path == '/api/explore' and json.loads(body) == {'package': package}
            assert test('window.exploreParents') == [None]
            call(element('#package')+'/clear', {})
            call(element('#package')+'/value', {'text':'org'})
            call(element('#package')+'/value', {'text':'.example.offline'})
            assert test('document.querySelector("#exploreStart").textContent === "查看已提交的探索"')
            assert test('!document.querySelector("#exploreAgain").disabled')
            assert test('!document.querySelector("#exploreStart").disabled')
            assert len(test('window.posts')) == 1
            assert test('document.querySelector("#stop").hidden')
            assert test('document.querySelectorAll("#history button").length === 1')
            assert test('document.querySelectorAll("#stats b").length === 8')
            assert test('document.querySelectorAll("#exports a[download]").length === 3')
            click('#exports a[target]')
            wait(lambda: len(call(base+'/window/handles')) == 3)
            discovery = next(w for w in call(base+'/window/handles') if w not in (console_window, other))
            call(base+'/window', {'handle':discovery})
            wait(lambda: test('document.body.innerText.includes("org.example.offline")'))
            assert test('document.body.innerText.includes("缺少原工作台设备绑定")')
            call(base+'/window', {'handle':console_window})
            call(base+'/refresh', {})
            wait(lambda: test('document.querySelector("#state").dataset.s === "blocked"'))
            assert test('document.querySelector("#target").textContent') == package
            assert test('document.querySelector("#package").value') == package
            assert test('!document.querySelector("#exploreConsent, input[type=checkbox]")')

            # Fresh page, so this observer counts only explicit export requests.
            observe_posts()
            explore_task, = (root/'clone-v1').glob('ex-*/task.json')
            key = explore_task.parent.name
            bundle = root/'exports'/key/'reports.zip'
            assert test('document.querySelector("#viewSummary").pathname') == f'/files/{key}/run-summary.json'
            assert test('!document.querySelector("#viewSummary").hasAttribute("download")')
            click('#viewSummary')
            wait(lambda: len(call(base+'/window/handles')) == 4)
            inline = next(w for w in call(base+'/window/handles') if w not in (console_window, other, discovery))
            call(base+'/window', {'handle':inline})
            wait(lambda: test('!!document.querySelector("pre")?.textContent'))
            viewed = test('document.querySelector("pre").textContent')
            assert json.loads(viewed) == json.loads(data)
            assert package not in viewed and key not in viewed
            call(base+'/window', {'handle':console_window})
            assert test('window.posts') == [] and not bundle.exists()
            for attempt in range(2):
                wait(lambda: test('!document.querySelector("#saveBundle").disabled'))
                click('#saveBundle')
                wait(lambda: test('!document.querySelector("#saveBundle").disabled && '
                                  'document.querySelector("#exportStatus").textContent.includes("已保存")'))
                message = test('document.querySelector("#exportStatus").textContent')
                assert str(bundle.relative_to(root)) in message and str(root) not in message
                assert test('window.posts') == [['/api/export/'+key, None]] * (attempt+1)
                assert set((root/'clone-v1').glob('*/task.json')) == {task, explore_task}
                assert list(bundle.parent.iterdir()) == [bundle]
                if attempt == 0:
                    original = bundle.stat()
                else:
                    assert os.path.samestat(original, bundle.stat())
                    assert original.st_mtime_ns == bundle.stat().st_mtime_ns
                with ZipFile(bundle) as archive:
                    reports = ['report.html', 'features.xlsx', 'cases.json']
                    assert archive.namelist() == reports + ['run-summary.json']
                    for name in reports:
                        content = archive.read(name)
                        assert content and content == (explore_task.parent/name).read_bytes()
                    assert json.loads(archive.read('run-summary.json')) == json.loads(viewed)
            print("Chrome viewed the redacted JSON inline and saved the same four-file ZIP twice without resubmitting.")
            click('#pairedMode')
            assert test('document.querySelectorAll("#history button").length === 1')
            assert test('document.querySelectorAll("#steps tr").length === 11')
            assert test('!document.querySelector("#start").disabled')
            assert test('!document.querySelector("#pairedForm input")')
            assert receipt.stat().st_mtime_ns == modified
            assert test('document.querySelector("#reviewStatus").innerText.includes("复核受阻")')
            rec = json.loads(explore_task.read_bytes())
            assert rec['profile'] == 'explore' and rec['origin'] == 'console'
            assert rec['status'] == 'blocked' and rec['exit_code'] == 2
            assert all(not (explore_task.parent/f).exists() for f in
                       ('deputy-consent.json', 'deputy.json', 'session.private.json'))
            assert len(list((root/'clone-v1').glob('*/task.json'))) == 2
            print("Chrome entered the package and submitted one read-only exploration. "
                  "No confirmation or consent field. Reload did not resubmit either task.")
            # A session interrupted after writing test data must not leave
            # either mode looking available. Use only an isolated synthetic row.
            observe_posts()
            other_key = 'ui-' + 'c'*16
            prior = root/'clone-v1'/other_key
            prior.mkdir()
            synthetic = dict(key=other_key, profile='paired', status='blocked', phase='first',
                             queued=1, restored=False, cleanup='unknown', exit_code=2)
            pending = prior/'candidate.tmp'
            def publish_row():
                pending.write_text(json.dumps(synthetic))
                pending.replace(prior/'task.json')
            publish_row()
            wait(lambda: test('document.querySelector("#queueStatus").textContent.includes("队列受阻") && '
                              'document.querySelector("#blockReason").innerText.includes("清理") && '
                              'document.querySelector("#blockReason").innerText.includes("'+other_key+'")'))
            assert test('document.querySelector("#start").disabled')
            assert test('document.querySelector("#blockReason").innerText.includes("清理")')
            click('#exploreMode')
            call(element('#package')+'/clear', {})
            call(element('#package')+'/value', {'text':package})
            assert test('document.querySelector("#exploreStart").disabled')
            assert test('!document.querySelector("input[type=checkbox],dialog,[role=dialog]")')
            click('#showBlocker')
            wait(lambda: test('document.querySelector("#history [aria-current=true]").innerText.includes("'
                              +other_key+'")'))
            assert test('document.querySelector("#pairedMode").getAttribute("aria-pressed") === "true"')
            assert test('document.querySelector("#start").disabled')
            synthetic['cleanup'] = 'confirmed'
            publish_row()
            wait(lambda: test('document.querySelector("#blockReason").innerText.includes("还原")'))
            assert test('document.querySelector("#start").disabled')
            synthetic['restored'] = True
            publish_row()
            wait(lambda: test('!document.querySelector("#start").disabled'))
            click('#exploreMode')
            assert test('!document.querySelector("#exploreStart").disabled')
            assert test('document.querySelector("#exploreStart").textContent === "查看已提交的探索"')
            assert test('window.posts') == []
            assert len(list((root/'clone-v1').glob('*/task.json'))) == 3
            assert not (prior/'deputy.json').exists() and receipt.stat().st_mtime_ns == modified
            print("Chrome blocked both modes for unknown cleanup or unrestored state, "
                  "located the previous task and resumed without submission.")
            click('#exploreStart')
            assert test('window.posts') == []
            click('#exploreAgain')
            wait(lambda: test('document.querySelectorAll("#history button").length === 2 && '
                              'document.querySelector("#state").dataset.s === "blocked" && '
                              '!document.querySelector("#exploreAgain").disabled'))
            assert test('window.exploreParents') == [key]
            assert len(test('window.posts')) == 1
            assert len(list((root/'clone-v1').glob('ex-*/task.json'))) == 2
            # Separate temporary queue, same extracted code. Opening the root
            # must also respect the restriction, independent of the URL hash.
            for fragment in ('', '#explore'):
                # switchMode rewrites the URL. Force a new document so a
                # hash-only navigation cannot inherit the last fetch observer.
                call(base+'/url', {'url':'about:blank'})
                call(base+'/url', {'url':'http://127.0.0.1:18767/'+fragment})
                wait(lambda: test('document.body.dataset.ready === "true"'))
                assert test('document.documentElement.dataset.exploreOnly === "true"')
                assert test('document.querySelector("#exploreMode").getAttribute("aria-pressed") === "true"')
                assert test('!document.querySelector("#exploreForm").hidden && document.querySelector("#start").disabled')
                observe_posts()
                click('#pairedMode')
                assert test('document.querySelector("#pairedForm").hidden && document.querySelector("#start").disabled')
                assert test('document.querySelector("#retry").hidden')
                click('#exploreMode')
                assert test('window.posts') == []
                assert not list((only/'clone-v1').glob('*/task.json'))
            call(element('#package')+'/value', {'text':package})
            click('#exploreStart')
            wait(lambda: test('document.querySelector("#state").dataset.s === "blocked"'))
            wait(lambda: test('document.querySelector("#exploreStart").textContent === "本次已提交"'))
            assert test('document.querySelector("#exploreStart").disabled')
            assert test('document.querySelector("#exploreAgain").hidden')
            test('document.querySelector("#exploreStart").dispatchEvent(new MouseEvent("click",{detail:1}))')
            (endpoint, body), = test('window.posts')
            assert endpoint == '/api/explore' and json.loads(body) == {'package':package}
            call(base+'/refresh', {})
            wait(lambda: test('document.querySelector("#state").dataset.s === "blocked"'))
            observe_posts()
            assert test('document.querySelector("#package").value') == package
            assert test('document.querySelector("#exploreStart").disabled')
            call(element('#package')+'/clear', {})
            click('#pairedMode')
            click('#exploreMode')
            assert test('document.querySelector("#package").value') == ''
            assert test('window.posts') == []
            call(element('#package')+'/value', {'text':package})
            assert test('document.querySelector("#exploreStart").textContent === "本次已提交"')
            assert test('document.querySelector("#exploreStart").disabled')
            test('document.querySelector("#exploreStart").dispatchEvent(new MouseEvent("click",{detail:1}))')
            assert test('window.posts') == []
            assert test('document.querySelectorAll("#history button").length === 1')
            saved, = (only/'clone-v1').glob('*/task.json')
            assert json.loads(saved.read_bytes())['profile'] == 'explore'
            assert not list(saved.parent.glob('deputy*.json'))
            print("Chrome respected exploration-only mode at both URLs. One exploration and zero paired tasks.")
            print("No enrolled phone. Exit 2 expected. No device session or physical credit.")
        finally:
            with urlopen(Request('http://127.0.0.1:18766'+base, method='DELETE'), timeout=10):
                pass
    finally:
        driver.terminate()
        driver.wait(timeout=10)


@contextmanager
def packaged_server(app, env, root, port, *flags):
    with subprocess.Popen([
        "python3", "-B", "-m", "workbench", "console", "--root", str(root),
        "--no-open", "--port", str(port), *flags,
    ], cwd=app, env=env, stdout=subprocess.PIPE) as server:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(server.stdout, selectors.EVENT_READ)
                url = f"http://127.0.0.1:{port}/".encode()
                if not selector.select(15) or server.stdout.readline().strip() != url:
                    raise SystemExit("Packaged server did not announce its loopback URL")
            yield
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


def smoke(tmp):
    subprocess.run(["unzip", "-q", ARCHIVE, "-d", tmp], check=True)
    app = tmp / NAME
    launcher = app / "Start.command"
    if not os.access(launcher, os.X_OK):
        raise SystemExit("Launcher lost its executable bit")
    subprocess.run(["bash", "-n", launcher], check=True)
    if (app / "SOURCE_COMMIT").read_text().strip() != git("rev-parse", "HEAD"):
        raise SystemExit("Source mismatch")
    digest = sha256((app / APK).read_bytes()).hexdigest()
    sidecar = (app / (APK + ".sha256")).read_text()
    if sidecar != digest + "\n" or digest != sha256((ROOT / APK).read_bytes()).hexdigest():
        raise SystemExit("Fixture mismatch")

    root = tmp / "empty workbench"
    root.mkdir()
    (root / "device.lock").touch()
    env = {"HOME": str(tmp), "PATH": str(tmp), "LANG": "C.UTF-8", "ATW_DEEPSEEK_OFFLINE": "1"}
    # Only Python on PATH. Never run adb or use a developer's existing workbench.
    (tmp / "python3").symlink_to(sys.executable)
    subprocess.run(["python3", "-B", "-c", "from workbench.clone.queue import build; print(build())"],
                   cwd=app, env=env, check=True, timeout=15)
    only = tmp / "explore only"
    only.mkdir()
    (only / "device.lock").touch()
    with packaged_server(app, env, root, 18765), packaged_server(
            app, env, only, 18767, "--no-deepseek", "--explore-only"):
        check_page(tmp)
        click_through(tmp, root, only)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        smoke(Path(directory))
