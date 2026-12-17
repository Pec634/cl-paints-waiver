"""Check scrolling and preservation of editable controls in Edge."""
import unittest
from pathlib import Path
import subprocess
import tempfile

EDGE = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')


class BrowserChecks:
    def browser(self, markup, assertions, width):
        static = (Path(__file__).resolve().parent / 'static').as_uri() + '/'
        markup = markup.decode().replace('src="/static/', 'src="' + static).replace('href="/static/', 'href="' + static)
        probe = """<p id="browser-result">PENDING</p><script>
        window.addEventListener('DOMContentLoaded', async () => {
          const assert = (condition, message) => { if (!condition) throw new Error(message); };
          const change = element => element.dispatchEvent(new Event('change', {bubbles:true}));
          try { %s document.getElementById('browser-result').textContent = 'PASS'; }
          catch (error) { document.getElementById('browser-result').textContent = 'FAIL: ' + error.message; }
        });</script>""" % assertions
        with tempfile.TemporaryDirectory(prefix='cl-admin-polish-') as directory:
            page = Path(directory) / 'page.html'
            page.write_text(markup.replace('</body>', probe + '</body>'), encoding='utf-8')
            result = subprocess.run([str(EDGE), '--headless', '--disable-gpu', '--no-sandbox', '--disable-software-rasterizer', '--no-first-run',
                '--window-size=' + str(width) + ',900', '--allow-file-access-from-files',
                '--user-data-dir=' + str(Path(directory) / 'profile'), '--dump-dom',
                '--virtual-time-budget=1500', page.as_uri()], capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=40)
            self.assertIn('<p id="browser-result">PASS</p>', result.stdout, result.stdout[-1800:] + result.stderr[-500:])


@unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
class AdminPolishBrowserTest(unittest.TestCase):
    def test_mobile_toolbar_stays_below_navigation_when_scrolling(self):
        markup=b'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
        <link rel="stylesheet" href="/static/styles.css"><link rel="stylesheet" href="/static/portal-experience.css"><link rel="stylesheet" href="/static/admin-workspace.css"></head><body>
        <div class="admin"><aside><div class="brand">CL Paints</div><nav><a href="/admin/dashboard">Dashboard</a><a href="/admin/bookings">Bookings</a></nav></aside><main>
        <nav class="portal-admin-toolbar"><a class="btn" href="#notifications">Notifications</a><a class="btn" href="#search">Search all records</a><a class="btn" href="#calendar">Calendar</a></nav>
        <section style="height:2500px">Records</section></main></div>
        <script src="/static/admin-mobile.js" defer></script><script src="/static/admin-workspace.js" defer></script></body></html>'''
        for width in (390,800,1280):
            with self.subTest(width=width):
                BrowserChecks.browser(self,markup, '''
                    const frame=()=>new Promise(resolve=>setTimeout(resolve,80));
                    await frame();window.scrollTo(0,500);await frame();
                    const header=document.querySelector('.admin > aside'),toolbar=document.querySelector('.portal-admin-toolbar');
                    if(innerWidth<=800){
                        const verify=()=>{
                            const nav=header.getBoundingClientRect(),bar=toolbar.getBoundingClientRect();
                            assert(bar.top>=nav.bottom-1,'Toolbar overlaps mobile navigation');
                            const top=document.elementFromPoint(nav.left+nav.width/2,Math.max(1,nav.top+10));
                            assert(header.contains(top),'Toolbar covers the top navigation');
                        };
                        verify();document.querySelector('.admin-menu-toggle').click();await frame();verify();
                        document.querySelector('.admin-menu-toggle').click();await frame();verify();
                        assert(getComputedStyle(toolbar).position==='sticky','Toolbar should stay available beneath navigation');
                    }else assert(getComputedStyle(toolbar).position!=='sticky','Desktop toolbar should retain its normal layout');
                ''',width=width)

    def test_workspace_controls_at_desktop_and_phone_widths(self):
        rows = ''.join('<tr><td>Record %s</td><td>Details</td></tr>' % i for i in range(80))
        markup = ('''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
        <link rel="stylesheet" href="/static/styles.css">
        <link rel="stylesheet" href="/static/admin-workspace.css">
        <link rel="stylesheet" href="/static/admin-polish.css">
        <link rel="stylesheet" href="/static/admin-navigation.css"></head><body>
        <div class="admin"><aside>Tools</aside><main><header><h1>Management</h1></header>
        <section class="panel"><h2>Records</h2><table><thead><tr><th>Name</th><th>Details</th></tr></thead><tbody>'''
        + rows + '''</tbody></table></section>
        <section class="panel"><h2>Notes</h2><form><textarea name="notes">Saved notes</textarea><button>Save</button></form></section>
        <details class="panel settings-fold"><summary>Settings</summary><div class="settings-fold-body"><h2>Business details</h2><input name="business" value="CL Paints"></div></details>
        <section class="panel"><h2>History</h2><p>All records retained.</p></section></main></div>
        <script src="/static/admin-polish.js" defer></script>
        <script src="/static/admin-navigation.js" defer></script></body></html>''').encode()
        for width in (1280, 390):
            with self.subTest(width=width):
                BrowserChecks.browser(self, markup, '''
                    const area = document.querySelector('.admin-table-scroll');
                    assert(area.scrollHeight > area.clientHeight, 'long table does not scroll');
                    area.scrollTop = 200;
                    assert(area.scrollTop > 0, 'table cannot be scrolled');
                    assert(area.tabIndex === 0 && area.getAttribute('aria-label'), 'scroll area is not keyboard accessible');
                    assert(document.querySelectorAll('tbody tr').length === 80, 'records lost');
                    assert(!document.querySelector('.admin-section-menu'), 'section jump field is still visible');
                    const back = document.querySelector('.admin-back-link');
                    assert(back && back.getBoundingClientRect().height >= 44, 'Back button has no usable target');
                    const backStyle = getComputedStyle(back);
                    assert(backStyle.fontWeight === '800' && backStyle.backgroundColor === 'rgb(16, 33, 63)', 'Back button is missing its bold navy style');
                    assert(document.querySelector('input[name=business]').value === 'CL Paints', 'settings value changed');
                    assert(document.querySelector('textarea').form.querySelector('button'), 'form controls lost');
                    assert(document.documentElement.scrollWidth <= innerWidth, 'workspace overflows viewport');
                ''', width=width)


if __name__ == '__main__':
    unittest.main()

