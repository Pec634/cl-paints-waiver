"""Exercise the till's actual basket, consent linking and small-screen layout."""
import unittest
import test_pos as fixtures
import test_native_form_browser as browser_helpers


@unittest.skipUnless(browser_helpers.EDGE.is_file(), 'Microsoft Edge is not installed')
class PosBrowserTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PosTest()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_card_auto_start_and_automatic_verification(self):
        response=self.fixture.create('Card')
        helper=browser_helpers.NativeFormBrowserTest.browser
        helper(self,self.fixture.admin.get(response.location).data, '''
            assert(window.readerStarts===1,'Reader preparation should start without a second tap');
        ''',setup="window.readerStarts=0;HTMLFormElement.prototype.requestSubmit=function(){window.readerStarts++;};")
        sale=fixtures.main.PosSale.query.one();path=f'/admin/pos/sales/{sale.id}'
        self.fixture.admin.post(path+'/start',data={'csrf_token':'admin-token'})
        helper(self,self.fixture.admin.get(path).data, '''
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(window.verifyCalls===1,'Payment must be verified automatically');
            assert(location.hash==='#verified-payment','Verified payment must open the confirmation');
        ''',setup="window.verifyCalls=0;window.fetch=async(url,options)=>{window.verifyCalls++;if(options.method!=='POST'||options.headers.Accept!=='application/json')throw Error('Unsafe payment check');return {ok:true,redirected:false,json:async()=>({status:'Paid',next_url:'#verified-payment'})};};")

    def test_paid_screen_waits_five_seconds_and_matches_portal_colours(self):
        self.fixture.create('Card');sale=fixtures.main.PosSale.query.one()
        sale.status='Paid';fixtures.main.db.session.commit()
        page=self.fixture.admin.get(f'/admin/pos/sales/{sale.id}?confirmed=1')
        browser_helpers.NativeFormBrowserTest.browser(self,page.data, '''
            assert(document.querySelector('.pos-payment-success').textContent.includes('Payment successful'),'Paid confirmation missing');
            assert(document.getElementById('pos-payment-state').dataset.state==='paid','Paid status banner missing');
            assert(document.getElementById('pos-return-countdown').textContent==='5','Countdown must start at five seconds');
            assert(window.successTimers.length===1&&window.successTimers[0].delay===5000,'Return must wait exactly five seconds');
            assert(getComputedStyle(document.querySelector('.pos-popup-heading')).backgroundColor==='rgb(16, 33, 63)','POS header must use portal navy');
            assert(getComputedStyle(document.querySelector('.pos-pay-link')).backgroundColor==='rgb(245, 47, 131)','Payment buttons must use portal pink');
        ''',setup="window.successTimers=[];const originalTimeout=window.setTimeout;window.setTimeout=(callback,delay,...args)=>{if(delay===5000){window.successTimers.push({callback,delay});return 1;}return originalTimeout(callback,delay,...args);};")

    def test_declined_card_has_clear_failed_state(self):
        response=self.fixture.create('Card');sale=fixtures.main.PosSale.query.one()
        self.fixture.admin.post(f'/admin/pos/sales/{sale.id}/start',data={'csrf_token':'admin-token'})
        browser_helpers.NativeFormBrowserTest.browser(self,self.fixture.admin.get(f'/admin/pos/sales/{sale.id}').data, '''
            await new Promise(resolve=>setTimeout(resolve,0));
            const state=document.getElementById('pos-payment-state');
            assert(state.dataset.state==='failed'&&state.textContent.includes('Payment failed'),'Declined card must show failed state');
        ''',setup="window.fetch=async()=>({ok:true,redirected:false,json:async()=>({status:'Failed'})});")

    def test_undo_customer_summary_touch_feedback_and_offline_payment(self):
        self.fixture.admin.post('/admin/pos/library',data=dict(csrf_token='admin-token',name='Test paint',price='7.50'))
        markup=self.fixture.admin.get('/admin/pos?q=Alex').data
        browser_helpers.NativeFormBrowserTest.browser(self,markup, '''
            const linked=document.querySelector('[data-waiver-id]');linked.click();
            assert(document.getElementById('pos-total-customer').textContent.includes(linked.dataset.waiverLabel),'Customer summary missing beside total');
            const tile=document.querySelector('.pos-product');tile.click();
            assert(tile.classList.contains('pos-tile-tapped'),'Tile tap feedback missing');
            const total=document.getElementById('pos-total').textContent;
            document.querySelector('#pos-basket .pos-line-heading button').click();
            assert(!document.getElementById('pos-undo-removal').hidden,'Undo missing after removal');
            document.getElementById('pos-undo-button').click();
            assert(document.getElementById('pos-total').textContent===total,'Undo did not restore quantity and total');
            assert(document.getElementById('pos-undo-removal').hidden,'Undo should close after use');
            window.dispatchEvent(new Event('offline'));
            assert(document.getElementById('pos-connection').dataset.state==='offline','Offline indicator missing');
            const event=new Event('submit',{bubbles:true,cancelable:true});
            document.getElementById('pos-checkout').dispatchEvent(event);
            assert(event.defaultPrevented&&document.getElementById('pos-error').textContent.includes('Reconnect'),'Offline payment must be stopped');
        ''')

    def test_basket_waiver_search_uses_overlay_and_large_tiles(self):
        self.fixture.admin.post('/admin/pos/library',data=dict(csrf_token='admin-token',name='Large tile',price='7.50'))
        markup=self.fixture.admin.get('/admin/pos?q=Alex').data
        for width in (1280,390):
            browser_helpers.NativeFormBrowserTest.browser(self,markup, '''
                const input=document.getElementById('pos-query'),dropdown=document.getElementById('pos-waiver-dropdown');
                assert(input.closest('.pos-sale-panel'),'Waiver search must be inside basket');
                if(innerWidth<900)document.querySelector('[data-pos-view="waivers"]').click();
                input.focus();
                assert(!dropdown.hidden&&input.getAttribute('aria-expanded')==='true','Search results did not open');
                assert(dropdown.matches(':popover-open'),'Results must be in the top layer');
                assert(dropdown.querySelector('.pos-waiver-name').textContent.trim(),'Person name missing');
                assert(dropdown.querySelector('.pos-waiver-email').textContent.includes('@'),'Linked email missing');
                assert(dropdown.querySelector('.pos-waiver-ref').textContent.trim(),'Waiver reference missing');
                const box=dropdown.getBoundingClientRect();
                assert(box.left>=0&&box.right<=innerWidth,'Dropdown overflows screen');
                input.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true}));
                assert(document.activeElement.hasAttribute('data-waiver-id'),'Arrow Down should focus a selectable result');
                input.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));
                assert(dropdown.hidden&&document.getElementById('pos-popup').open,'Escape should close only the dropdown');
                input.blur();input.focus();assert(!dropdown.hidden,'Dropdown should reopen');
                document.querySelector('.pos-basket-heading').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));
                assert(dropdown.hidden,'Clicking outside must close the dropdown');
                input.blur();input.focus();
                const link=dropdown.querySelector('[data-waiver-id]');link.click();
                assert(dropdown.hidden&&document.getElementById('pos-waiver-id').value===link.dataset.waiverId,'Choosing a waiver must link it and close results');
                const product=document.querySelector('.pos-product');
                assert(product.getBoundingClientRect().height>=130,'Till tiles should be larger');
                assert(document.documentElement.scrollWidth<=innerWidth,'Till overflows screen');
            ''',width=width)

    def test_new_search_clears_recent_filter_and_all_dates_can_be_restored(self):
        markup=self.fixture.admin.get('/admin/pos?q=Alex&recent=1').data
        browser_helpers.NativeFormBrowserTest.browser(self,markup, '''
            const query=document.getElementById('pos-query'),recent=document.getElementById('pos-recent-waivers');
            assert(recent.checked,'Explicit recent filter missing');
            query.value='Alex Smith';query.dispatchEvent(new Event('input',{bubbles:true}));
            await new Promise(resolve=>setTimeout(resolve,300));
            assert(!recent.checked&&window.lookupUrl.searchParams.get('recent')==='0','New query must search all dates');
            recent.checked=true;recent.dispatchEvent(new Event('change',{bubbles:true}));
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(document.getElementById('pos-waiver-search-status').textContent.includes('Older waivers are hidden'),'Filter scope missing');
            const all=document.getElementById('pos-search-all-waivers');
            assert(!all.hidden,'Search all action missing');all.click();
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(!recent.checked&&all.hidden&&window.lookupUrl.searchParams.get('recent')==='0','Search all did not remove filter');
        ''',setup="window.fetch=async(url)=>{window.lookupUrl=new URL(url);return {ok:true,redirected:false,json:async()=>({html:'<p>No matches</p>',count:0})};};")

    def test_waiver_results_scroll_without_moving_dropdown_header(self):
        markup=self.fixture.admin.get('/admin/pos?q=Alex').data
        for width in (1280,390):
            browser_helpers.NativeFormBrowserTest.browser(self,markup, '''
                if(innerWidth<900)document.querySelector('[data-pos-view="waivers"]').click();
                document.getElementById('pos-query').focus();
                const dropdown=document.getElementById('pos-waiver-dropdown'),results=document.getElementById('pos-waiver-results');
                const sample=results.querySelector('.pos-waiver');
                for(let i=0;i<12;i++)results.append(sample.cloneNode(true));
                const heading=dropdown.querySelector('.pos-waiver-dropdown-heading');
                const top=heading.getBoundingClientRect().top;
                assert(results.scrollHeight>results.clientHeight,'Waiver results need a scroll area');
                results.scrollTop=results.scrollHeight;
                assert(results.scrollTop>0,'Waiver results must scroll');
                assert(Math.abs(heading.getBoundingClientRect().top-top)<1,'Dropdown heading should stay visible');
                assert(dropdown.scrollTop===0,'Only the results list should scroll');
                assert(results.tabIndex===0,'Keyboard users must be able to focus the scroll area');
            ''',width=width)

    def test_basket_link_remove_and_mobile_width(self):
        page = self.fixture.admin.get('/admin/pos?q=Alex')
        browser_helpers.NativeFormBrowserTest.browser(self, page.data, '''
            const checkout = document.getElementById('pos-checkout');
            assert(checkout.querySelector('button').disabled, 'empty sale can be submitted');
            document.querySelector('[data-waiver-id]').click();
            assert(document.getElementById('pos-waiver-id').value, 'waiver was not linked');
            document.getElementById('pos-item-name').value = '<img src=x onerror=alert(1)>';
            document.getElementById('pos-item-quantity').value = '3';
            document.getElementById('pos-item-price').value = '0.10';
            document.getElementById('pos-add-item').requestSubmit();
            assert(document.getElementById('pos-total').textContent.includes('0.30'), 'decimal total is wrong');
            assert(!document.querySelector('#pos-basket img'), 'item name interpreted as HTML');
            const data = JSON.parse(document.getElementById('pos-items').value);
            assert(data[0].price === '0.10' && data[0].quantity === 3, 'checkout data is wrong');
            assert(!checkout.querySelector('button').disabled, 'cash checkout remains disabled');
            document.getElementById('pos-clear-waiver').click();
            assert(!document.getElementById('pos-waiver-id').value, 'waiver was not cleared');
            document.querySelector('#pos-basket button').click();
            assert(checkout.querySelector('button').disabled, 'removed basket can be submitted');
            assert(document.documentElement.scrollWidth <= innerWidth, 'till overflows phone width');
        ''', width=390)


if __name__ == '__main__':
    unittest.main()
