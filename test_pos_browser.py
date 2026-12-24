"""Exercise the till's actual basket, consent linking and small-screen layout."""
import unittest
import test_pos as fixtures
import test_native_form_browser as browser_helpers


ANDROID_TILL = {'User-Agent': 'Mozilla/5.0 CLPaintsPOSAndroid/0.3 SumUpNative/2'}
LEGACY_ANDROID_TILL = {'User-Agent': 'Mozilla/5.0 CLPaintsPOSAndroid/0.2 SumUpNative/1'}


@unittest.skipUnless(browser_helpers.EDGE.is_file(), 'Microsoft Edge is not installed')
class PosBrowserTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PosTest()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_card_button_requires_android_till(self):
        admin = self.fixture.admin
        admin.post('/admin/pos/library', data=dict(csrf_token='admin-token', name='Face paint', price='7.50'))
        browser = browser_helpers.NativeFormBrowserTest.browser
        for headers, unavailable in (({}, True), (ANDROID_TILL, False)):
            with self.subTest(headers=headers):
                markup = admin.get('/admin/pos', headers=headers).data
                browser(self, markup, '''
                    document.querySelector('.pos-product').click();
                    const button = document.getElementById('pos-card-pay');
                    assert(button.textContent.trim() === 'Card', 'Card button must keep its till label');
                    assert(button.disabled === window.readerUnavailable, 'Only the Android till can start card payments');
                    const status = document.getElementById('pos-card-status');
                    assert(status.closest('#pos-payment'), 'Payment shortcut must show the readiness status beside Card');
                    assert(button.classList.contains('pos-card-ready') === !window.readerUnavailable, 'Card highlight must match enabled state');
                    if (window.readerUnavailable) {
                        assert(status.textContent.includes('Open the CL Paints POS Android app to take card payments.'), 'Browser users need reader instructions');
                    } else {
                        assert(status.dataset.state === 'ready', 'Ready status missing');
                        assert(getComputedStyle(button).backgroundColor === 'rgb(23, 116, 67)', 'Enabled card button must be green');
                    }
                    document.getElementById('pos-clear-basket').click();
                    assert(button.disabled && !button.classList.contains('pos-card-ready'), 'Empty basket must disable Card');
                    document.querySelector('.pos-product').click();
                    assert(button.disabled === window.readerUnavailable, 'Refilling basket must recalculate Card availability');
                ''', setup=f'window.readerUnavailable={str(unavailable).lower()};')

    def test_card_auto_start_and_automatic_verification(self):
        response=self.fixture.create('Card')
        helper=browser_helpers.NativeFormBrowserTest.browser
        self.assertNotIn(b'data-reader-start', self.fixture.admin.get(response.location).data)
        helper(self,self.fixture.admin.get(response.location, headers=ANDROID_TILL).data, '''
            assert(window.readerStarts===1,'Reader preparation should start without a second tap');
        ''',setup="window.readerStarts=0;HTMLFormElement.prototype.requestSubmit=function(){window.readerStarts++;};")
        sale=fixtures.main.PosSale.query.one();path=f'/admin/pos/sales/{sale.id}'
        self.fixture.admin.post(path+'/start',data={'csrf_token':'admin-token'}, headers=ANDROID_TILL)
        helper(self,self.fixture.admin.get(path).data, '''
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(window.verifyCalls===1,'Payment must be verified automatically even on a hidden reader return');
            assert(location.hash==='#verified-payment','Verified payment must open the confirmation');
        ''',setup="""
            Object.defineProperty(document,'hidden',{value:true});
            location.hash='#sumup_transaction=TX_TEST_123';
            window.verifyCalls=0;
            window.fetch=async(url,options)=>{
                window.verifyCalls++;
                if(options.method!=='POST'||options.credentials!=='same-origin'||options.headers.Accept!=='application/json'
                    ||options.body.get('csrf_token')!=='admin-token'||options.body.get('transaction_code')!=='TX_TEST_123') {
                    throw Error('Incorrect payment verification request');
                }
                return {ok:true,redirected:false,json:async()=>({status:'Paid',next_url:'#verified-payment'})};
            };
        """)

    def test_card_verification_retries_after_reconnect_without_overlap(self):
        self.fixture.create('Card')
        sale = fixtures.main.PosSale.query.one()
        path = f'/admin/pos/sales/{sale.id}'
        self.fixture.admin.post(path+'/start', data={'csrf_token':'admin-token'}, headers=ANDROID_TILL)
        browser_helpers.NativeFormBrowserTest.browser(self, self.fixture.admin.get(path).data, '''
            assert(window.paymentChecks.length===1,'A pending sale must check immediately');
            window.dispatchEvent(new Event('online'));
            document.dispatchEvent(new Event('visibilitychange'));
            assert(window.paymentChecks.length===1,'Verification requests must not overlap');

            window.tillOnline=false;
            window.dispatchEvent(new Event('offline'));
            window.paymentChecks[0]({ok:false,redirected:false});
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(document.getElementById('pos-payment-state').textContent.includes('retry'),'Retry status missing');
            assert(document.querySelector('[data-payment-verify] button'),'Manual check is missing');

            window.tillOnline=true;
            window.dispatchEvent(new Event('online'));
            assert(window.paymentChecks.length===2,'Reconnection must check immediately');
            window.paymentChecks[1]({ok:true,redirected:false,json:async()=>({status:'Failed'})});
            await new Promise(resolve=>setTimeout(resolve,0));
            window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
            assert(window.paymentChecks.length===2,'A finished payment should not be checked again');
        ''', setup="""
            window.tillOnline=true;
            Object.defineProperty(navigator,'onLine',{get:()=>window.tillOnline});
            window.paymentChecks=[];
            window.fetch=(url,options)=>new Promise(resolve=>window.paymentChecks.push(resolve));
        """)

    def test_prepared_card_page_hands_off_in_android_with_manual_fallback(self):
        admin = self.fixture.admin
        browser = browser_helpers.NativeFormBrowserTest.browser
        for headers, token, native in ((ANDROID_TILL, 'a' * 24, True), (LEGACY_ANDROID_TILL, 'b' * 24, False)):
            with self.subTest(headers=headers):
                self.fixture.create('Card', sale_token=token)
                sale = fixtures.main.PosSale.query.filter_by(reference='POS-' + token).one()
                page = admin.post(f'/admin/pos/sales/{sale.id}/start', data={'csrf_token': 'admin-token'}, headers=headers)
                self.assertIn(b'sumupmerchant://pay/1.0?', page.data)
                # Give the manual link an observable browser target without starting a checkout.
                markup = page.data.replace(b'sumupmerchant://pay/1.0?', b'#reader-launch?')
                browser(self, markup, '''
                    await new Promise(resolve => setTimeout(resolve, 0));
                    const launch = document.querySelector('[data-reader-launch]');
                    assert(launch.hasAttribute('data-native-auto') === window.nativeReader, 'Only the current till app can launch from the prepared page');
                    if (window.nativeReader) {
                        assert(document.getElementById('pos-payment-state').textContent.includes('Opening card reader'), 'Prepared page should explain the reader handoff');
                    }
                    assert(location.hash === '', 'The prepared page must not navigate to the reader link by itself');
                    launch.click();
                    assert(location.hash.startsWith('#reader-launch?'), 'The reader link must remain available for a manual tap');
                ''', setup=f'window.nativeReader={str(native).lower()};')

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

    def test_waivers_and_history_open_only_as_popups(self):
        self.fixture.admin.post('/admin/pos/library',data=dict(csrf_token='admin-token',name='Large tile',price='7.50'))
        markup=self.fixture.admin.get('/admin/pos').data
        for width in (1280,390):
            browser_helpers.NativeFormBrowserTest.browser(self, markup, """
                const get=id=>document.getElementById(id);
                const waivers=get('pos-waiver-panel'), history=get('pos-history');
                assert(!waivers.open&&!history.open, 'Popups should start closed');
                assert(!get('pos-add-item'), 'Custom item form must be removed');
                document.querySelector('[data-pos-shortcut="history"]').click();
                assert(history.open&&history.matches(':modal'), 'History did not open as a modal');
                history.querySelector('[data-pos-section-close]').click();
                assert(!history.open&&get('pos-popup').open, 'Closing history closed the till');
                document.querySelector('[data-pos-shortcut="waivers"]').click();
                assert(waivers.open&&waivers.matches(':modal'), 'Waivers did not open as a modal');
                assert(document.activeElement===get('pos-query'), 'Waiver search did not receive focus');
                const box=waivers.getBoundingClientRect();
                assert(box.left>=0&&box.right<=innerWidth, 'Waiver dialog overflows the screen');
                waivers.querySelector('[data-pos-section-close]').click();
                assert(!waivers.open&&get('pos-popup').open, 'Closing waivers closed the till');
                const product=document.querySelector('.pos-product');
                assert(product.getBoundingClientRect().height>=130, 'Till tiles should be large');
            """, width=width)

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
                const query=document.getElementById('pos-query');
                query.scrollIntoView({block:'center'});
                query.focus();
                const dropdown=document.getElementById('pos-waiver-panel'),results=document.getElementById('pos-waiver-results');
                const sample=results.querySelector('.pos-waiver');
                for(let i=0;i<12;i++)results.append(sample.cloneNode(true));
                const heading=dropdown.querySelector('.pos-section-dialog-heading');
                const top=heading.getBoundingClientRect().top;
                assert(results.scrollHeight>results.clientHeight,'Waiver results need a scroll area');
                results.scrollTop=results.scrollHeight;
                assert(results.scrollTop>0,'Waiver results must scroll');
                assert(Math.abs(heading.getBoundingClientRect().top-top)<1,'Dropdown heading should stay visible');
                assert(dropdown.scrollTop===0,'Only the results list should scroll');
                assert(results.tabIndex===0,'Keyboard users must be able to focus the scroll area');
            ''',width=width)

    def test_basket_link_remove_and_mobile_width(self):
        self.fixture.admin.post('/admin/pos/library', data=dict(
            csrf_token='admin-token', name='<img src=x onerror=alert(1)>', price='0.10'))
        page = self.fixture.admin.get('/admin/pos?q=Alex')
        browser_helpers.NativeFormBrowserTest.browser(self, page.data, '''
            const cash = document.getElementById('pos-cash-open');
            assert(cash.disabled, 'empty sale can be submitted');
            document.querySelector('[data-waiver-id]').click();
            assert(document.getElementById('pos-waiver-id').value, 'waiver was not linked');
            const tile = document.querySelector('.pos-product');
            for(let i=0;i<3;i++) tile.click();
            assert(document.getElementById('pos-total').textContent.includes('0.30'), 'decimal total is wrong');
            assert(!document.querySelector('#pos-basket img'), 'item name interpreted as HTML');
            const data = JSON.parse(document.getElementById('pos-items').value);
            assert(data[0].price === '0.10' && data[0].quantity === 3, 'checkout data is wrong');
            assert(!cash.disabled, 'cash checkout remains disabled');
            document.getElementById('pos-clear-waiver').click();
            assert(!document.getElementById('pos-waiver-id').value, 'waiver was not cleared');
            document.querySelector('#pos-basket button').click();
            assert(cash.disabled, 'removed basket can be submitted');
            assert(document.documentElement.scrollWidth <= innerWidth, 'till overflows phone width');
        ''', width=390)

    def test_till_sections_and_cash_controls_fit_phone_tablet_and_desktop(self):
        admin = self.fixture.admin
        Form = fixtures.main.native_form_models[0]
        fixtures.main.db.session.add(Form(kind='giveaway', title='Family giveaway',
            terms='Review the rules before entering.', enabled=True, fields_json='[]'))
        fixtures.main.db.session.commit()
        for index in range(5):
            admin.post('/admin/pos/library', data=dict(csrf_token='admin-token', price='7.50',
                name=f'Long item name for the till with extra information {index}'))
        product_ids = [product.id for product in fixtures.main.PosProduct.query.order_by(fixtures.main.PosProduct.id)]
        response = admin.post('/admin/pos/library/order',
            data=dict(csrf_token='admin-token', product_id=product_ids, columns=3))
        self.assertEqual(response.status_code, 200)
        markup = admin.get('/admin/pos?q=Alex', headers=ANDROID_TILL).data
        for width, height in ((320,568), (390,844), (667,375), (768,1024), (1280,800)):
            with self.subTest(width=width, height=height):
                browser_helpers.NativeFormBrowserTest.browser(self, markup, '''
                    assert(innerWidth === EXPECTED_WIDTH && innerHeight === EXPECTED_HEIGHT, 'Test viewport was not applied');
                    const find = selector => document.querySelector(selector);
                    const rect = element => element.getBoundingClientRect();
                    const popup = find('#pos-popup');
                    const content = popup.querySelector('.pos-popup-content');
                    const library = find('#pos-library');
                    const basket = find('.pos-sale-panel');
                    const history = find('#pos-history');
                    const layout = find('.pos-till-layout');
                    assert(find('.pos-event-controls').contains(find('#pos-add-booking-time-link')),
                        'Extra time must be reachable from event controls');
                    assert(library.querySelector('.pos-library-toolbar').contains(find('#pos-show-all-items')),
                        'Clear filters must be available beside search');
                    assert(layout.querySelector('.pos-product-grid').dataset.columns === '3', 'Three-column layout preference missing');
                    assert(rect(layout).height > 0, 'Till notices collapsed the workspace');
                    assert(history instanceof HTMLDialogElement && !history.open, 'History must be closed on the till');
                    find('button[data-waiver-id]').click();
                    assert(!find('#pos-waiver-panel').open, 'Linking a waiver should close its popup');
                    assert([library,basket].every(area => rect(area).width > 0 && rect(area).height > 0), 'Till sections are missing');
                    if (innerWidth < 720) {
                        assert(rect(library).bottom <= rect(basket).top,
                            'Stacked till sections overlap or are out of order');
                    } else {
                        assert(rect(library).right <= rect(basket).left,
                            'Till columns overlap');
                    }
                    for (const node of [content,layout,library,basket]) {
                        assert(node.scrollWidth <= node.clientWidth + 1, node.id + ' has horizontal overflow');
                    }
                    const tiles = [...library.querySelectorAll('.pos-product')];
                    tiles.forEach(tile => tile.click());
                    assert(find('#pos-basket').children.length === tiles.length, 'Product tiles stopped adding to the basket');
                    assert(tiles.every(tile => tile.dataset.basketQuantity === '1'), 'Tiles do not show their basket count');
                    const footer = find('.pos-till-shortcuts');
                    const total = find('#pos-mobile-basket-total');
                    find('[data-pos-shortcut="basket"]').click();
                    assert(footer.querySelector('[aria-current="location"]').dataset.posShortcut === 'basket',
                        'Basket shortcut is not highlighted after opening it');
                    assert(rect(footer).height > 0 && rect(footer).bottom <= innerHeight + 1,
                        'Till tabs and total must stay inside the viewport');
                    assert(total.textContent.trim() === find('#pos-total').textContent.replace('Total', '').trim(),
                        'Footer total does not match the basket');
                    assert(find('#pos-waiver-id').value && find('#pos-new-waiver').getClientRects().length &&
                        find('#pos-basket-giveaway').getClientRects().length, 'Waiver actions are missing from the linked basket');
                    const cash = find('#pos-cash-open');
                    assert(cash.form === find('#pos-checkout') && basket.contains(cash), 'Cash payment is outside the basket checkout');
                    find('[data-pos-shortcut="payment"]').click();
                    assert(document.activeElement === cash, 'Pay shortcut did not focus the available payment control');
                    assert(footer.querySelector('[aria-current="location"]').dataset.posShortcut === 'payment',
                        'Pay shortcut is not highlighted');
                    cash.click();
                    const tender = find('#pos-cash-tender');
                    assert(document.activeElement === tender, 'Opening cash payment did not focus tender');
                    tender.value = '50.00';
                    tender.dispatchEvent(new Event('input', {bubbles:true}));
                    const confirm = find('#pos-cash-confirm');
                    assert(!confirm.disabled, 'Cash checkout does not accept sufficient tender');
                    confirm.scrollIntoView({block:'center'});
                    assert(rect(footer).bottom <= innerHeight + 1 && rect(total).height > 0,
                        'Scrolling to cash confirmation hid the footer total');
                    const button = rect(confirm);
                    const hit = document.elementFromPoint(button.left + button.width / 2, button.top + button.height / 2);
                    assert(confirm.contains(hit), 'Cash confirmation is clipped or covered by another control');
                    assert(content.scrollWidth <= content.clientWidth + 1, 'Opening cash added horizontal overflow');
                '''.replace('EXPECTED_WIDTH',str(width)).replace('EXPECTED_HEIGHT',str(height)), viewport=(width,height))


if __name__ == '__main__':
    unittest.main()
