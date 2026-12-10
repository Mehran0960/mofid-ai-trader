# mofid-ai-trader

سامانهٔ پایش ۲۴/۷ بازارهای جهانی و اقتصاد، تحلیل چندافقی و معاملهٔ آزمایشی/کنترل‌شده برای کارگزاری مفید (EasyTrader)، با ساعت ایران و کنترل ریسک.

راهبرد اولویت افق کوتاه‌تر و نقدشوندگی، بدون محدودکردن نگهداری روندهای بزرگ‌تر، در [سند هدف راهبردی](docs/strategy-objective.md) ثبت شده است.

**مغز مشترک بازار و اقتصاد:** Worker `mofid-cross-asset-watch` هستهٔ واحد اخبار، تقویم اقتصادی، دارایی‌های جهانی و مطالعات تاریخی رویداد برای هر دو ربات مفید و تبدیل است. تبدیل از طریق Service Binding داخلی از همین Worker استفاده می‌کند؛ آداپتر فقط‌خواندنی مفید نیز زمینهٔ مشترک را به گزارش اسکن خود اضافه می‌کند. قیمت/دفتر سفارش، موجودی، قواعد ریسک و اجرای هر پلتفرم مستقل می‌مانند. تحلیل AI لایهٔ کمکی است و نبود آن دادهٔ معتبر خبر/قیمت را از دسترس خارج نمی‌کند. قرارداد و مرزهای این معماری در [سند هوش مشترک بازار](docs/SHARED-MARKET-INTELLIGENCE.md) آمده است.

## وضعیت واقعی پروژه

- **ورود UI:** تأییدشده با Chrome و Playwright در GitHub Actions؛ آخرین اجرای موفق: [گزارش ورود](https://github.com/Mehran0960/mofid-ai-trader/actions/runs/47569980262).
- **پایش بازار داخلی:** Worker `mofid-market-monitor` هر پنج دقیقه یک snapshot عمومی MarketWatch می‌گیرد. این Worker به حساب کارگزاری متصل نیست و امکان سفارش‌گذاری ندارد. در ممیزی ۶ دسامبر ۲۰۲۶ خطاهای HTTP 530 و داده‌های کهنه ثبت شده بود؛ پس از تغییرات ۸ دسامبر، اجرای موفق تازه بازار هنوز باید تأیید شود.
- **پایش صندوق‌ها:** Worker `mofid-fundai-market-feed` هر پنج دقیقه در جلسه صندوق‌ها اجرا می‌شود و فقط داده قیمت/عمق/جریان را می‌خواند. تا وقتی Secret با نام `FUNDAI_API_KEY` تنظیم نشود، داده واقعی دریافت نمی‌کند.
- **پایش جهانی ۲۴/۷ و اخبار:** Worker `mofid-cross-asset-watch` با Cron فعال `*/15 * * * *` مستقل از ساعت بازبودن بازارها، هر ۱۵ دقیقه ۱۵ نماد/شاخص جهانی، ۱۶ فید RSS/Atom (۱۰ منبع رسمی و ۶ ناشر مستقل تجمیعی) و یک جست‌وجوی جهانی GDELT را بررسی می‌کند؛ تحلیل AI حداکثر هر ۳۰ دقیقه اجرا می‌شود. این پایش در شب، تعطیلات و زمان بسته‌بودن بورس ایران ادامه دارد. GDELT و Google News منابع کشف سرنخ‌اند، نه تأیید مستقل؛ منابع اولیه شامل Federal Reserve، BLS، EIA و ECB هستند. Yahoo Finance endpoint عمومی و غیررسمی است و صرفاً زمینهٔ قیمتی می‌دهد، نه قیمت اجرایی.
- **تقویم اقتصادی رسمی:** رویدادهای FOMC/Fed و BEA از Worker کلان همگام می‌شوند؛ تقویم ماهانهٔ BLS به‌دلیل مسدودبودن ICS/دامنهٔ اصلی از egress کلادفلر، روزانه ساعت ۰۷:۰۰ تهران از mirror رسمی BLS در GitHub Actions خوانده و با OIDC به endpoint جداگانهٔ `/calendar-ingest` منتقل می‌شود. فقط ردیف‌های دارای زمان صریح پذیرفته می‌شوند؛ در اجرای موفق ۹ دسامبر، ۶ رویداد BLS در D1 ذخیره شد. منطقهٔ زمانی و دقت ساعت رویداد حفظ می‌شود.
- **اعتبارسنجی خبر:** خروجی AI به شناسهٔ خبرهای واقعی متصل می‌شود. چند لینک از یک ناشر، چند تأیید مستقل محسوب نمی‌شوند؛ اثر قیمتیِ خبر تک‌منبعی یا صرفاً رسمی تا زمان تأیید مستقل و واکنش بازار `UNCERTAIN` می‌ماند. احتمال عددی یا اعتماد کالیبره‌شده هنوز تولید نمی‌شود و همهٔ خروجی‌ها `NO_AUTOMATED_TRADE` دارند.
- **استقرار موتور رویداد (۹ دسامبر ۲۰۲۶):** Worker چندماژولی `mofid-cross-asset-watch` به‌روزرسانی شد؛ bindingهای AI و D1 و Cron پانزده‌دقیقه‌ای حفظ شدند. Worker دریافت عمومی بازار `mofid-broker-market-feed` نیز مسیر مجزای OIDC برای ورود رویدادهای عمومی BLS دارد؛ این مسیر هیچ دادهٔ حساب یا سفارشی نمی‌پذیرد.
- **مرورگر و حساب کارگزاری:** workflow خصوصی `mofid-account-snapshot.yml` برای یک تلاش فقط‌خواندنی روزانه در پنجرهٔ ۱۲:۰۵ تا ۱۲:۲۰ تهران (شنبه تا چهارشنبه) زمان‌بندی شده است؛ push و اجرای دستی خارج از پنجره پیش از خواندن Secretها skip می‌شوند. دو Secret با نام‌های `USERNAME` و `PASSWORD` لازم‌اند؛ اجرای push اخیر عمداً خارج از پنجره skip شد، بنابراین هنوز موفقیت ورود روزانه در پنجرهٔ مجاز اثبات نشده است. هیچ مسیر سفارش واقعی در این workflow فعال نیست.
- **پایش پیوسته مرورگر:** فایل `mofid/session_supervisor.py` در مخزن وجود دارد، اما در گردش‌کارهای فعلی شاخه اصلی به‌صورت نشست مداوم زمان‌بندی نشده است؛ بنابراین نباید آن را در حال اجرا فرض کرد.
- **اصل بهره‌برداری:** سامانه رخدادمحور و کم‌تراکنش است؛ نمونه‌برداری پنج‌دقیقه‌ای داده به معنی تصمیم یا معامله هر پنج دقیقه نیست. رخداد باید با منبع مستقل، مسیر انتقال به اقتصاد ایران و تأیید داخلی بررسی شود.
- **تازگی داده:** هر snapshot بازار باید ساعت رویداد حداکثر ۲۴۰ ثانیه‌ای داشته باشد. دادهٔ خارج از جلسه، تاریخ نامعتبر، پاسخ ناقص یا پوشش ناکافی از موتور تصمیم کنار گذاشته می‌شود.
- **موتور جریان نقدینگی:** کل MarketWatch تازه ابتدا به تفکیک سهام، صندوق طلا، درآمد ثابت، سایر صندوق‌ها، کالا و انرژی دسته‌بندی می‌شود؛ سپس بر اساس ارزش معاملات از هر گروه نمونهٔ نقدشونده گرفته می‌شود (سقف‌های پیش‌فرض: ۶۰ سهام، ۱۵ طلا، ۱۰ اوراق/درآمد ثابت، ۱۰ صندوق درآمد ثابت، ۵ صندوق دیگر، ۵ کالا و ۵ انرژی). برای هر نماد نمونه، endpoint روز جاری `ClientType/GetClientType/{insCode}/1/0` فراخوانی می‌شود؛ endpoint انبوه `ClientTypeAll` فقط برای پژوهش تاریخی است و در مسیر زنده استفاده نمی‌شود. پوشش ارزش معاملات هر کلاس و درصد موفقیت درخواست‌ها محاسبه می‌شود؛ جهت جریان نهادی فقط وقتی پذیرفته می‌شود که خالص خرید حقوقی و خالص فروش حقیقیِ متناظر همدیگر را تأیید کنند، حداقل ۳ نماد و پوشش حداقل ۴۰٪ وجود داشته باشد. خالص حقیقی و حقوقی با هم جمع نمی‌شوند. جهت پایدار به تأیید حداقل ۲ snapshot از ۳ snapshot تازه نیاز دارد.
- **کنترل زمان:** ورود بازار برای سفارش در بازهٔ ۰۹:۰۵ تا ۱۲:۲۵ تهران محدود است؛ علاوه بر ساعت، تأیید صریح بازبودن بازار از کارگزاری و بازبودن خود نماد لازم است. تعطیلات و توقف نماد به‌صورت fail-closed عمل می‌کنند.
- **دادهٔ بک‌تست:** گزارش Paper اکنون به endpoint تاریخچهٔ معاملات TSETMC (تیک‌های `nTran/hEven/pTran/qTitTran/canceled`) متصل است و آن‌ها را به کندل‌های یک‌دقیقه‌ای OHLCV واقعی تجمیع می‌کند. منبع هنوز در جلسهٔ زندهٔ بعدی از نظر دسترسی/تازگی باید تأیید شود؛ تا آن زمان گزارش عملکرد تولید نمی‌شود.
- **موتور سیگنال آزمایشی:** پنج خانوادهٔ مستقل را می‌سنجد: همگرایی روند، شکست ۲۰ کندلی، پولبک روند، مومنتوم ۲۰ کندلی و بازگشت به میانگین در روند بلندمدت صعودی. امتیاز صرفاً برای رتبه‌بندی است و احتمال برد نیست؛ هنوز هیچ استراتژی‌ای مجوز سفارش واقعی نگرفته است.
- **کنترل ریسک Paper:** هزینهٔ رفت‌وبرگشت، لغزش، حداقل ارزش سفارش ۵ میلیون ریال، ریسک ۰٫۵٪ هر موقعیت، سقف زیان روزانه ۱٫۵٪، توقف افت کل ۲۰٪ از اوج، حداکثر دو موقعیت هم‌زمان و مواجههٔ کل ۷۰٪. این حدود فقط برای شبیه‌سازی و Paper Trading هستند.
- **خواندن خصوصی موجودی، سفارش‌ها و پرتفوی:** ورود UI و درخواست‌های فقط‌خواندنی موجودی/قدرت خرید، فهرست سفارش‌ها و نشانه‌های صفحهٔ پرتفوی با موفقیت آزمایش شده‌اند. خروجی‌های حساب فقط در D1 خصوصی خوانده می‌شوند و snapshot پس از مصرف حذف می‌شود؛ هیچ مبلغ، تعداد دارایی یا وضعیت خصوصی حساب در مخزن یا لاگ عمومی منتشر نمی‌شود.
- **اجرای سفارش:** غیرفعال است. هیچ خرید، فروش، ویرایش یا لغو سفارشی انجام نشده است. Paper-only بودن، قفل قطعی فعلی است.

## تنظیمات اولیهٔ Paper Trading

این اعداد فقط پارامترهای آزمایشی برای آزمون موتور هستند، نه توصیهٔ نهایی تخصیص سرمایه:

| پارامتر | مقدار آزمایشی |
|---|---:|
| ریسک هر موقعیت | ۰٫۵٪ ارزش فرضی حساب |
| سقف زیان روزانه | ۱٫۵٪ ارزش فرضی حساب |
| سقف افت کل از اوج ارزش حساب | ۲۰٪؛ توقف ورود جدید و بستن موقعیت باز |
| سقف هر موقعیت | ۳۵٪ ارزش حساب |
| سقف مواجههٔ کل | ۷۰٪ ارزش حساب |
| حداکثر موقعیت باز | ۲ |
| حداقل ارزش سفارش خرید آنلاین | ۵ میلیون ریال |
| حداکثر سفارش روزانه | ۲ |
| ارسال سفارش واقعی | غیرفعال |

## منبع اصلی استقرار Worker بین‌بازاری

مسیر رسمی استقرار Worker، `cloudflare/mofid-cross-asset-watch/` است؛ کپی نگهداری‌شده در `cloudflare/workers/mofid-cross-asset-watch/` باید همواره با آن یکسان بماند. ماژول مشترک `event-engine.mjs` پارس خبر/تقویم و کنترل شواهد را نگه می‌دارد. Workflow استقرار ابتدا SQL idempotent تقویم را روی D1 اجرا می‌کند و سپس Worker را مستقر می‌کند؛ اگر Secret مربوط به توکن Cloudflare در GitHub موجود نباشد، استقرار خودکار انجام نمی‌شود و Workflow هشدار می‌دهد.

## سرویس پایش بازار

- Health: `https://mofid-market-monitor.m-hoseyni-6966.workers.dev/health`
- Snapshot آخر: `https://mofid-market-monitor.m-hoseyni-6966.workers.dev/latest`
- تاریخچهٔ یک نماد با کد ابزار: `/history?ins_code=...`

این سرویس فقط دادهٔ عمومی بازار را نگه می‌دارد؛ به حساب کارگزاری متصل نیست و امکان سفارش‌گذاری ندارد. Cron فعال: `*/5 5-9 * * SAT,SUN,MON,TUE,WED` بر مبنای UTC؛ گیت داخلی Worker داده را فقط از ساعت ۰۹:۰۰ تا ۱۲:۳۵ تهران می‌پذیرد.

برای اطلاعات خصوصی حساب، Worker و D1 جداگانهٔ `mofid-private-account-state` وجود دارد. Worker فقط مسیر ingest با OIDC امضاشدهٔ GitHub Actions را می‌پذیرد؛ مسیر عمومی خواندن حساب ندارد. Snapshot پس از دریافت از D1 خصوصی حذف می‌شود.

## Workflowها

- **Mofid UI login check (no API, no trading):** تأیید ورود و نمایش عناصر غیرحساس رابط کاربری.
- **Mofid safety engine and market-data check:** اجرای آزمون‌های ایمنی و یک درخواست بازار عمومی، فقط‌خواندنی؛ لاگ فقط متادیتای تجمیعی مثل تعداد ردیف‌ها و وضعیت وجود تاریخ را نشان می‌دهد، نه قیمت‌ها یا دادهٔ حساب.
- **Mofid Cloudflare monitor health check:** بررسی دسترسی Worker و کامپایل کد پایش، تیک و گزارش Paper.
- **Mofid Tehran market session monitor (paper only):** نشست مرورگر پیوسته اکنون در گردش‌کارهای فعال main زمان‌بندی نشده است؛ این قابلیت صرفاً کد موجود/نمونه است.
- **Mofid read-only private account snapshot:** یک ورود عادی از UI، خواندن فقط‌خواندنی موجودی/قدرت خرید و فهرست سفارش‌ها، انتقال با GitHub OIDC کوتاه‌عمر به فضای خصوصی Cloudflare و حذف snapshot پس از خواندن؛ هیچ سفارش واقعی ارسال نمی‌شود.
  زمان‌بندی: شنبه تا چهارشنبه ساعت ۱۲:۱۰ تهران (۰۸:۴۰ UTC). خود برنامه فقط در بازهٔ ۱۲:۰۵ تا ۱۲:۲۰ تهران مجاز به ورود است؛ اجرای دستی خارج از بازه پیش از خواندن Secretها متوقف می‌شود. برای اجرا، دو Secret مخزن `USERNAME` و `PASSWORD` لازم‌اند. رویدادهای push صرفاً پیش‌آزمون امن هستند و هرگز به ورود حساب راه نمی‌دهند.

در اجرای قبلی پژوهش، ۵۷ تست موفق شدند. بک‌تست واقعی روی ۵ نماد، در نمونهٔ کامل بازده منفی نشان داد و تعداد معاملات خارج از نمونه برای تأیید مزیت کافی نبود؛ به همین دلیل استراتژی قدیمی از اجرای واقعی منع شده است. نسخهٔ جدید مقایسهٔ پنج خانوادهٔ سیگنال و اسکن روزانهٔ نامزدها را اضافه می‌کند؛ تا عبور از آزمون توسعه/اعتبارسنجی/آزمون نهایی، قفل سفارش واقعی حفظ می‌شود.

## مسیر عملیاتی بعدی

1. اسکن روزانهٔ نامزدها پس از پایان بازار و ذخیرهٔ JSON/CSV/Markdown در Artifact.
2. مقایسهٔ پنج خانوادهٔ استراتژی روی حداکثر ۳۰ نماد نقدشونده و انتخاب فقط با دادهٔ توسعه/اعتبارسنجی.
3. یک آزمون زمانی نهاییِ دست‌نخورده برای تنها گزینهٔ منتخب؛ در صورت شکست یا نمونهٔ کم، عدم ارتقا.
4. ثبت و مدیریت Paper positionها با بررسی قیمت بازگشایی، محدودیت ریسک، توقف روزانه و سقف افت کل.
5. فقط پس از عملکرد مثبتِ کافی خارج از نمونه و Paper، بررسی جداگانهٔ adapter سفارش، تأییدهای اجرا و kill switch.

## امنیت

- مخزن عمومی است؛ Secretها را در کد، Issue، لاگ، Artifact یا Commit قرار ندهید.
- هیچ Workflow مربوط به Pull Requestهای عمومی به Secret دسترسی ندارد.
- نشست پایش بازار یک بار تلاش ورود انجام می‌دهد؛ OTP یا چالش امنیتی را دور نمی‌زند و در صورت شکست متوقف می‌شود.
- Worker عمومی بازار هیچ اطلاعات حسابی نگه نمی‌دارد. اطلاعات حساب فقط از مسیر OIDC به D1 خصوصی جداگانه ارسال می‌شود؛ مسیر عمومی برای خواندن آن وجود ندارد و snapshot پس از مصرف حذف می‌شود.
- نشست مرورگر موقت است و پس از بررسی بسته می‌شود.
- موجودی/قدرت خرید و خلاصهٔ whitelist‌شدهٔ سفارش‌ها فقط در D1 خصوصی و موقت ذخیره می‌شوند؛ snapshot پس از دریافت حذف شده است. اطلاعات پرتفوی، کوکی‌ها، توکن‌ها و صفحه‌های حساب نباید در لاگ عمومی، مخزن یا Artifact ذخیره شوند.
- برداشت محدود به حساب بانکی مالک، جلوی زیان معاملاتی یا فروش/خرید نامناسب را نمی‌گیرد.

## منبع فنی

انتخابگرهای فرم ورود، نشانگر منوی اصلی و ابعاد viewport با بررسی پروژهٔ عمومی [AutoBuy-MofidBroker](https://github.com/Mahdi-mghs/AutoBuy-MofidBroker) شناسایی شدند؛ کد سفارش‌گذاری آن به این مخزن منتقل نشده است. مرجع عمومی endpoint دادهٔ بازار در [مخزن TSETMC endpoint reference](https://github.com/solitraderbusiness/tsetmc-mcp/blob/main/docs/endpoints.md) است؛ این منبع جامعه‌محور است و جایگزین API رسمی و تضمین‌شده نیست.


## ارزیابی تاریخی چندبازه‌ای

برای جلوگیری از بهینه‌سازی صرفاً بر اساس معاملات زیاد، مسیر پژوهش تاریخی چندافقی اجرا می‌شود: ۳۰ نماد نقدشونده برای تاریخچهٔ روزانه و ۸ نماد برتر برای دادهٔ تیک درون‌روزی در پژوهش هفتگی استفاده می‌شوند؛ اسکن فرصت روزانه روی حداکثر ۵۰ نماد اجرا می‌شود؛ پژوهش تاریخی روزانه همچنان روی ۳۰ نماد است؛ پژوهش سنگین تیک به‌صورت هفتگی اجرا می‌شود تا فشار به منبع TSETMC کنترل شود.

- **ساعتی و درون‌روزی:** تاریخچهٔ معاملات TSETMC به کندل‌های یک‌دقیقه‌ای OHLCV تجمیع می‌شود؛ نتایج افق ۶۰ و حداکثر ۲۱۰ دقیقه جداگانه گزارش می‌شوند.
- **روزانه، هفتگی و ماهانه:** تاریخچهٔ روزانهٔ OHLC از endpoint عمومی TSETMC دریافت می‌شود و پنج خانوادهٔ استراتژی روی افق‌های نگهداری ۱، ۵ و ۲۰ جلسه مقایسه می‌شوند. توسعه، اعتبارسنجی و آزمون نهایی زمانی از هم جدا هستند؛ فقط یک گزینهٔ منتخب روی آزمون نهایی سنجیده می‌شود.
- **رتبه‌بندی فرصت‌ها:** فیلترهای ورود همچنان اجباری‌اند؛ امتیاز پیوسته فقط برای رتبه‌بندی فرصت‌های واجد شرایط استفاده می‌شود و احتمال آماری سود نیست. نسبت سود خالص هدف به هزینه‌ها نیز در رتبه‌بندی لحاظ می‌شود.
- **تعداد معاملات:** در Paper حداکثر دو موقعیت باز و دو ورود جدید در هر جلسه مجاز است؛ تعداد واقعی می‌تواند کمتر یا صفر باشد. ورود فقط در صورت برتری سیگنال و تأیید محدودهٔ بازگشایی انجام می‌شود.
- **واقع‌گرایی شبیه‌سازی:** امکان نگهداری شبانه، بررسی حد ضرر/هدف در همان کندل ورود و پرشدن محافظه‌کارانه در شکاف قیمتی بازگشایی اضافه شده است. کارمزد دوطرفه و لغزش قیمت نیز در نتیجه منظور می‌شوند.
- **آزمون خارج از نمونه:** هم تاریخچهٔ تیک درون‌روزی و هم تاریخچهٔ روزانه با تفکیک زمانی ۷۰/۳۰ ارزیابی می‌شوند؛ دادهٔ قبل از شروع بازهٔ نگه‌داشته‌شده فقط برای گرم‌کردن اندیکاتورها است و اجازهٔ ورود در آن بازه داده نمی‌شود. گزارش در صورت کم بودن تعداد جلسات یا معاملات بسته، صریحاً «نمونه ناکافی» اعلام می‌کند.
- **سوگیری بقا:** انتخاب نمادهای نقدشوندهٔ امروز برای تاریخچهٔ گذشته می‌تواند نمادهای حذف‌شده/کم‌نقدشونده را جا بیندازد؛ بنابراین نتایج، بک‌تست کاملِ بدون سوگیری کل بازار نیستند. اگر Snapshot معتبر Worker در ابتدای اجرا موجود نباشد، MarketWatch عمومی TSETMC فقط برای شناسایی و رتبه‌بندی کد نمادها استفاده می‌شود؛ قیمت‌های آن وارد شبیه‌سازی نمی‌شوند و تمام نقاط ورود/خروج از تاریخچهٔ معاملات یا OHLC روزانه ساخته می‌شوند. نتیجهٔ مثبت این مسیر به‌تنهایی مجوز معاملهٔ واقعی نخواهد بود.

Workflow جدید `Mofid historical multi-horizon research` پس از پایان جلسهٔ معمول بازار تهران اجرا می‌شود و گزارش را در خلاصهٔ اجرای GitHub Actions می‌نویسد. در صورت نبود snapshot تازه یا کافی نبودن تاریخچه، به‌جای ساختن نتیجه، وضعیت «داده ناکافی» اعلام می‌شود.

**مبنای Paper:** ۱۰۰٬۰۰۰٬۰۰۰ ریال (۱۰ میلیون تومان) سرمایهٔ مجازی برای آزمون اندازهٔ سفارش؛ این مبلغ موجودی واقعی حساب نیست.

**وضعیت فعلی:** مسیر کدنویسی و آزمون اضافه شده است؛ هنوز گزارش تاریخی معتبر و نتیجهٔ سودآوری از اجرای این Workflow تأیید نشده است. سفارش‌گذاری واقعی همچنان غیرفعال است.


## Daily opportunity scanner (paper only)

Workflow مستقل **Mofid daily opportunity scan (paper only)** پس از پایان هر جلسهٔ تهران اجرا می‌شود و حداکثر ۵۰ نماد نقدشونده را از snapshot پایشگر یا MarketWatch عمومی برای یافتن تاریخچه بررسی می‌کند. فقط نمادهای دارای حداقل ۱۲۰ کندل کامل وارد ارزیابی استراتژی می‌شوند؛ گزارش، تعداد تاریخچه‌های ناکافی و علت رد هر فیلتر را جداگانه ثبت می‌کند. پنج خانوادهٔ مستقل سیگنال (همگرایی روند، شکست ۲۰ کندلی، پولبک روند، مومنتوم ۲۰ کندلی و بازگشت به میانگین در روند صعودی) مقایسه می‌شوند. فقط آخرین کندل روزانهٔ کامل و تاریخچهٔ هم‌جلسه مجاز است.

از پنج خانواده، فقط `breakout_20` (افق ۲۰ جلسه) که در آخرین آزمون تاریخیِ دست‌نخورده نامزد منتخب شد اجازهٔ ورود به دفترکل Paper را دارد؛ سایر خانواده‌ها صرفاً به‌عنوان نامزد پژوهشی/فهرست نظارتی نمایش داده می‌شوند تا پس از یک اعتبارسنجی زمانی مستقل ارتقا یابند. این انتخاب هنوز مجوز سفارش واقعی نیست و نمونهٔ آزمون نهایی برای اثبات پایداری کافی نیست.

گزارش هر اجرا در GitHub Actions Summary و به‌صورت JSON/CSV/Markdown در Artifact نودروزه منتشر می‌شود. وضعیت دفترکل مجازی نیز در فایل `paper-portfolio-state.json` نگهداری و در اجرای بعدی بازیابی می‌شود: وجه نقد فرضی، موقعیت‌ها، سیگنال‌های در انتظار بازگشایی، معاملات بسته‌شده و افت سرمایه. اگر وضعیت قبلی بازیابی نشود، سامانه به‌جای صفرکردن حساب و ادامهٔ معامله، ورود جدید را متوقف می‌کند. خروجی، فهرست نامزدهای **Paper** برای جلسهٔ بعدی است؛ ورود فقط در صورتی معتبر محسوب می‌شود که قیمت بازگشایی بعدی در محدودهٔ ورود مبتنی بر ATR قرار بگیرد. هیچ سفارش کارگزاری ارسال نمی‌شود. اگر دادهٔ لحظه‌ای پهنای بازار در دسترس نباشد، رژیم بازار از بازده روزانهٔ همان نمادهای تاریخی محاسبه می‌شود؛ یک منبع صعودی به‌تنهایی فقط وضعیت خنثی با نصف ریسک می‌دهد و وضعیت صعودی کامل به تأیید هم‌زمان هر دو منبع نیاز دارد. دفترکل جلسات ثبت‌شده بین دو اجرا را به ترتیب بازپخش می‌کند؛ سیگنال ورودِ جامانده منقضی می‌شود و موقعیتی که برای یک جلسه دادهٔ آن گم شده باشد در اولین قیمت بازگشاییِ قابل‌مشاهده بسته می‌شود. بازیابی مجدد همان جلسه فقط برای حساب بدون موقعیت/سفارش/معامله انجام می‌شود تا سیگنالِ مسدودشده به‌علت نبود زمینهٔ لحظه‌ای، بدون دوباره‌کاری قابل ارزیابی باشد.

## انتخاب استراتژی تاریخی

اسکن فرصت روزانه تا سقف ۵۰ نماد را برای تاریخچهٔ روزانه بررسی می‌کند؛ پژوهش تاریخی چندافقی جداگانه همچنان از ۳۰ نماد برای ارزیابی توسعه/اعتبارسنجی زمانی استفاده می‌کند. پنج خانوادهٔ استراتژی با فیلترهای هزینه، رژیم بازار و کیفیت داده مقایسه می‌شوند. فقط یک استراتژی/افق که هم در توسعه و هم در اعتبارسنجی حداقل تعداد معاملات، سود خالص مثبت، Profit Factor و افت سرمایهٔ محدود داشته باشد برای یک‌بار آزمون نهایی انتخاب می‌شود. اگر هیچ گزینه‌ای از فیلترها عبور نکند، هیچ استراتژی‌ای به مرحلهٔ نهایی یا اجرای واقعی ارتقا نمی‌یابد.

برای جلوگیری از مصرف بی‌رویهٔ endpoint تیک، پژوهش چندافقی سنگین فقط چهارشنبه‌ها (پس از پایان بازار) اجرا می‌شود؛ اسکن روزانهٔ سبک‌تر گزارش فرصت‌های جلسهٔ بعد را تولید می‌کند. سقف اولیهٔ پرتفوی Paper به دو موقعیت هم‌زمان، ۰٫۵٪ ریسک برای هر موقعیت و حداکثر ۱٫۵٪ زیان روزانه محدود است.


## Overnight historical flow and cross-market research

The after-hours research layer now includes:

- Full historical TSETMC real/legal client-type series retrieval by instrument, plus a dated endpoint for one completed session.
- A five-session flow analyzer that requires repeated legal-person accumulation/distribution with the real-person counterflow agreeing; legal and real sides are counterpart views and are never added as separate cash sources.
- A scheduled, read-only cross-section scanner that ranks liquid names separately by asset class and emits sustained-flow watchlists with coverage diagnostics.
- Initial cross-market lead/lag research primitives for commodities, currencies, yields, global equity risk and sector drivers; these outputs remain research bias, not a probability or order signal.

See [Overnight cross-asset design](docs/OVERNIGHT-CROSS-ASSET.md).

**Operational status (7 December 2026):** The cross-asset Worker is deployed and two consecutive successful 15/15-symbol runs have stored 30 quote snapshots and 2,008 daily bars across 4 global instruments (502 bars each). Global history coverage remains incomplete and no macro-news items were collected; therefore no global forecast is enabled. The read-only Mofid broker quote Worker is deployed at [health](https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev/health) and [latest quotes](https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev/latest); both endpoints return HTTP 200, but the broker quote table is still empty pending the next in-session Mofid run. The session runner now has a native Mofid-catalogue fallback for up to 300 active symbols when TSETMC crosswalk is unavailable. A separate native-quote engine now builds technical watch candidates from Mofid-only samples (1h/2h returns, turnover acceleration, spread and same-class breadth) without fabricating TSETMC institutional-flow evidence. These candidates are diagnostics only until broker account, price-band, fee, sellable-quantity and order-lifecycle gates pass. Runner start at 08:20 Tehran is pre-open/login and does not mean equities trade then; the equity market state is PREOPEN until exactly 09:00 Tehran, and `evaluate_order` blocks equity orders before that time. TSETMC CDN 530/timeouts still prevent reliable live flow coverage. Latest Paper scan (7 December 2026): 50 symbols selected, 25 had at least 120 daily bars, 3 momentum candidates were retained for research only, and the historically selected `breakout_20` strategy produced zero Paper-eligible entries; market regime was NEUTRAL, with no open Paper positions and no private account data used. The historical flow watchlist and cross-market research bias are not yet integrated into the persistent paper ledger or an order-intent engine. Mofid's officially documented offline-order flow is verified for IPO requests only; a general-purpose offline conditional order flow is not assumed. The next live session now records only public catalogue/quote field names and the static min/max/step constraints exposed by the visible order form; it never records actual input values. This schema discovery is required before mapping Mofid price bands, lot constraints and commission into the risk gate. Ordinary live order submission remains blocked until the visible UI lifecycle and account/price/fee reconciliation are verified. `LIVE_ORDERS_ENABLED=false`; no live orders are sent.


## انتخاب فرصت و کنترل سفارش آفلاین (۹ دسامبر ۲۰۲۶)

- اسکن روزانه علاوه بر نامزدهای تحقیقاتی، فقط از میان گزینه‌های دارای مجوز Paper، حداکثر سه مورد را با بازده هدف خالص و نسبت سود به زیان رتبه‌بندی می‌کند. «سه» سقف فهرست است، نه سهمیه؛ صفر یا یک فرصت معتبر کاملاً قابل‌قبول است.
- shortlist به‌تنهایی سفارش نمی‌سازد. پیش از هر سفارش باید قیمت و دادهٔ تازه، نماد/ISIN یکتا و فعال، قیمت مجاز، حجم/lot، کارمزد، موجودی قابل‌استفاده، سفارش‌های باز و وضعیت واقعی جلسه مجدداً بررسی شوند.
- دو موتور ریسک هم‌راستا شدند: ریسک هر معامله ۰٫۵٪، زیان روزانه ۱٫۵٪، افت کل ۲۰٪، ذخیرهٔ نقد ۱۵٪، سقف هر نماد ۳۵٪، مواجههٔ کل ۷۰٪، حداکثر دو موقعیت و حداکثر دو خرید جدید در روز. فروش برای کاهش ریسک با سقف خرید جدید مسدود نمی‌شود.
- فایل `mofid/offline_order_review.py` فقط تصمیم پیش‌گشایش را محاسبه می‌کند: نگه‌دار، پیشنهاد لغو پیش از بازگشایی، یا نیازمند تطبیق. سفارش پس از بازشدن بازار هرگز کورکورانه لغو نمی‌شود؛ ممکن است بخشی یا تمام آن انجام شده باشد.
- **ثبت/لغو زندهٔ سفارش هنوز غیرفعال است.** آداپتر ثبت یک‌بارهٔ آفلاین در کد وجود دارد، اما آداپتر لغو، پایش زمان‌بندی‌شدهٔ پیش‌گشایش و چرخهٔ تطبیق وضعیت سفارش هنوز در UI مفید اثبات نشده‌اند. تا تکمیل این‌ها، policy اجازهٔ ارسال سفارش آفلاین زنده را نمی‌دهد؛ هیچ سفارش واقعی با این تغییرات ثبت یا لغو نمی‌شود.


## Persistent intraday opportunity watch (9 December 2026)

- The public broker market-feed Worker now has a read-only `/opportunity-history` endpoint, capped at 300 symbols, 40 samples per symbol, and six hours of history. It contains no account or order data.
- `mofid/opportunity_scan.py` rebuilds 1h/2h/4h baselines from D1 on each scheduled scan, so runner restarts no longer erase the historical context. Reports are saved as the `mofid-intraday-opportunity-watch` artifact for seven days.
- The scanner requires fresh quotes, at least six observations, positive short-horizon trend, turnover acceleration, spread no wider than 1%, and sufficient positive market breadth. Three is a cap, not a trade quota.
- This is a research watchlist, not a calibrated forecast or order authorization. `execution_authorized=false` and `live_orders_enabled=false` remain enforced.


## Continuous authenticated Mofid market watch (9 December 2026)

- The previously implemented `mofid/session_supervisor.py` is now scheduled in three Tehran-local windows: 08:20–13:10 Sat–Wed, 13:15–18:05 Sat–Wed, and 11:40–15:05 Thursday. GitHub Actions schedule triggers are only entry points; the supervisor itself enforces the market-window gate and exits outside it.
- It uses a read-only Mofid browser session, discovers the public active-symbol catalogue, rotates through up to 300 symbols in batches of 100, and ingests broker-native quotes into the public D1 feed using a one-time GitHub OIDC token. TSETMC exact-match flow data remains separate and is never fabricated when unavailable.
- The supervisor reads private account/order state only for internal preflight diagnostics; it emits availability/schema metadata, not balances, holdings, credentials or order values. It never clicks final submit, amend or cancel controls.
- The worker OIDC allowlist explicitly includes this workflow on `main`. Public quote ingest remains isolated from order/account APIs; live orders remain disabled.
- The workflow requires `USERNAME` and `PASSWORD` GitHub Actions secrets. If missing, it fails closed before broker login.
