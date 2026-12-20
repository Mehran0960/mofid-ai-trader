# mofid-ai-trader

سامانهٔ پایش ۲۴/۷ بازارهای جهانی و اقتصاد، تحلیل چندافقی و معاملهٔ آزمایشی/کنترل‌شده برای کارگزاری مفید (EasyTrader)، با ساعت ایران و کنترل ریسک.

راهبرد اولویت افق کوتاه‌تر و نقدشوندگی، بدون محدودکردن نگهداری روندهای بزرگ‌تر، در [سند هدف راهبردی](docs/strategy-objective.md) ثبت شده است.

## وضعیت اصلاح مانیتور زندهٔ بورس مفید — ۱۶ دسامبر ۲۰۲۶

- **علت‌یابی:** پاسخ زندهٔ CDN اصلی TSETMC شامل ۴٬۳۴۳ ردیف بود و هر ۴٬۳۴۳ ردیف `dEven=0` داشتند؛ فیلدی که تاریخ معامله را مشخص نمی‌کند. Worker قدیمی این مقدار را تاریخ نامعتبر تلقی می‌کرد. همچنین parser قدیمی نام نماد/شرکت و قیمت/حجم را از نام‌فیلدهای ناسازگار با قالب فشردهٔ فعلی می‌خواند.
- **اصلاح Worker:** هر دو نسخهٔ `cloudflare/mofid-market-monitor/index.js` و `cloudflare/workers/mofid-market-monitor/index.js` از `market-watch-freshness.mjs` استفاده می‌کنند. `dEven=0` فقط وقتی پذیرفته می‌شود که هدر HTTP `Date` با روز تهران منطبق و حداکثر ۱۸۰ ثانیه قدیمی باشد؛ زمان هر نماد نیز باید داخل جلسهٔ سهام و حداکثر ۵ دقیقه کهنه باشد. نگاشت قالب فشردهٔ `lva/lvc`, `pdv/pcl`, `qtc/qtj`, `ztt` اصلاح شد. درصد تغییر از قیمت آخر و قیمت مرجع محاسبه می‌شود؛ اختلاف خام `pcpc` به‌اشتباه درصد تلقی نمی‌شود.
- **اصلاح مسیر Python:** `mofid/market_data.py` هدر تاریخ پاسخ و سن آن را نگه می‌دارد؛ `mofid/live_market_ingest.py` نیز برای `dEven=0` همان کنترل تاریخ/تازگی و aliasهای فشرده را اعمال می‌کند. نبود هدر معتبر باعث رد داده می‌شود، نه استنباط خوش‌بینانه.
- **تأیید دسترسی منبع:** اجرای فقط‌خواندنی [Workflow داده‌گیری تهران](https://github.com/Mehran0960/mofid-ai-trader/actions/runs/49691095754) در ۱۶ دسامبر، از CDN اصلی ۴٬۳۴۳ ردیف گرفت؛ هدر `Date` روز جاری تهران را با سن ۱٫۵۶ ثانیه نشان می‌داد. مسیر جایگزین رسمی `webgw.tse.ir` در همان runner برای MarketDate/ETF/اوراق در دسترس نبود.
- **استقرار:** نسخهٔ Cloudflare با شناسهٔ `11d7f3e1-c535-4d45-a35a-b2b3e4bd52a4` در ۱۶ دسامبر با ۱۰۰٪ ترافیک مستقر شد؛ D1 و Service Binding قبلی حفظ و Cron پانزده‌دقیقه‌ای بدون تغییر باقی ماند.
- **وضعیت آزمون نهایی:** [اجرای CI شمارهٔ 49691502971](https://github.com/Mehran0960/mofid-ai-trader/actions/runs/49691502971) روی commit نهایی این اصلاحات موفق شد؛ آزمون‌های Python، رگرسیون `dEven=0`، نگاشت compact و بررسی syntax هر دو Worker سبز شدند. اجرای [Workflow داده‌گیری شمارهٔ 49691290127](https://github.com/Mehran0960/mofid-ai-trader/actions/runs/49691290127) نیز موفق بود، اما مرحلهٔ ingest را به‌علت خارج‌بودن از پنجرهٔ مجاز بازار اجرا نکرد.
- **محدودیت اثبات عملیاتی:** probe شبکه در ۰۴:۴۷ تهران، ۴٬۳۴۳ ردیف و هدر تاریخ معتبر با سن ۱٫۷۲ ثانیه گرفت؛ چون بیرون از جلسهٔ بازار بود، ردیف قابل‌معامله‌ای تولید نشد. در آخرین بررسی، `mofid-market-monitor/latest` خالی و جدول `market_snapshots` در D1 دارای صفر ردیف بود. بنابراین سلامت کد و استقرار تأیید شده، اما دریافت و ذخیرهٔ مظنهٔ زنده هنوز تأیید نشده است. `dEven=0` تاریخ رسمی معامله را اثبات نمی‌کند؛ هدر پاسخ و زمان هر ردیف صرفاً کنترل محافظه‌کارانه‌اند. سفارش واقعی در هر دو کارگزاری غیرفعال است.

**مغز مشترک بازار و اقتصاد:** Worker `mofid-cross-asset-watch` هستهٔ واحد اخبار، تقویم اقتصادی، دارایی‌های جهانی و مطالعات تاریخی رویداد برای هر دو ربات مفید و تبدیل است. تبدیل از طریق Service Binding داخلی از همین Worker استفاده می‌کند؛ آداپتر فقط‌خواندنی مفید نیز زمینهٔ مشترک را به گزارش اسکن خود اضافه می‌کند. قیمت/دفتر سفارش، موجودی، قواعد ریسک و اجرای هر پلتفرم مستقل می‌مانند. تحلیل AI لایهٔ کمکی است و نبود آن دادهٔ معتبر خبر/قیمت را از دسترس خارج نمی‌کند. قرارداد و مرزهای این معماری در [سند هوش مشترک بازار](docs/SHARED-MARKET-INTELLIGENCE.md) آمده است.

## وضعیت واقعی پروژه — ممیزی ۱۳ دسامبر ۲۰۲۶

- **مدل پروژهٔ «تبدیل مفید»:** یک لایهٔ مشترک برای خبر، تقویم و نمای بین‌بازاری؛ دو آداپتور مستقل برای داده، ریسک، حساب، Paper و اجرای مفید و تبدیل. هیچ موجودی، قیمت اجرایی یا دستور سفارش بین دو کارگزاری قابل‌جایگزینی نیست.
- **سرویس مشترک Cloudflare:** `mofid-cross-asset-watch` مستقر و از Tabdeal با Service Binding و از Mofid با درخواست فقط‌خواندنی مصرف می‌شود. در بررسی زندهٔ ۱۳ دسامبر، ۱۵ نماد قیمت و ۱۲۰ خبر دیده شد؛ اما فقط ۱ از ۱۵ قیمت تازه بود و بقیه بازارها بسته بودند. بنابراین `/trading-context` وضعیت `DEGRADED` و مجوز سفارش را صریحاً `false` برمی‌گرداند. تقویم ۱۹ رویداد داشت اما بخشی از همگام‌سازی BLS با HTTP 403 مواجه بود؛ دادهٔ مشتقات عمومی نیز برای ۲ نماد از ۴ نماد کامل بود.
- **اعتبارسنجی کد:** پس از اصلاح تست زمان‌بندی UTC، اجرای `Mofid safety engine and market-data check` در ۱۳ دسامبر، ۳۸۹ تست پایتون، تست‌های Node و smoke test فقط‌خواندنی سرویس مشترک را با موفقیت گذراند. گزارش اجرای موفق: https://github.com/Mehran0960/mofid-ai-trader/actions/runs/49064660573
- **بازار داخلی مفید — مسدودکنندهٔ اصلی:** تا زمان ممیزی، جدول‌های snapshot محلی مفید خالی بودند. `mofid-market-monitor` آخرین وضعیت قابل‌مشاهدهٔ خود را با صفر ردیف نشان می‌داد و تلاش‌های TSETMC از مسیر Worker با timeout / HTTP 530 یا دادهٔ کهنه روبه‌رو شده بودند. پس از اجرای ingest در ۱۳ دسامبر، مرحلهٔ جمع‌آوری به‌دلیل خارج‌بودن از پنجرهٔ بازار اجرا نشد و اسکن فرصت‌ها `NO_HISTORY` با صفر نماد بازیابی‌شده گزارش کرد؛ اجرای سبز به معنی دریافت دادهٔ بازار نیست.
- **FundAI:** زمان‌بندی این منبع غیرفعال است؛ اجراهای قبلی به‌دلیل نبود `FUNDAI_API_KEY` مسدود شده بودند. تا قبل از تأیید منبع، کلید معتبر و سقف اعتبار/هزینه، زمان‌بندی آن نباید فعال شود.
- **پایش جهانی و خبر:** سرویس مشترک به‌صورت مستقل کار می‌کند؛ خبرهای تأییدنشده یا رویدادهای دارای تطبیق ضعیف صرفاً فرضیه‌اند و نمی‌توانند جهت معامله یا احتمال عددی تولید کنند. در وضعیت دادهٔ ناقص، تصمیم باید `WAIT / NO TRADE` بماند.
- **پژوهش تاریخی:** اجرای هم‌پوشان پژوهش اکنون در صف می‌ماند و اجرای قبلی را لغو نمی‌کند (PR #60 ادغام شده). این تغییر فقط پایداری پژوهش را بهتر می‌کند و هیچ استراتژی یا مجوز سفارشی را تغییر نمی‌دهد.
- **حساب و سفارش مفید:** ورود/خواندن حساب، در صورت اجرا، فقط‌خواندنی است. اجرای بررسی حساب در ۱۳ دسامبر بیرون از پنجرهٔ مجاز تشخیص داده شد و پیش از مرحلهٔ خواندن اطلاعات ورود متوقف شد. مسیرهای ارسال سفارش آنلاین و آفلاین همچنان قفل‌اند؛ لغو، partial-fill و pre-open revalidation هنوز برای چرخهٔ عمومی سفارش به‌طور کامل اثبات نشده‌اند.
- **تبدیل / Tabdeal:** دادهٔ یک‌دقیقه‌ای در پایگاه Shadow تا زمان ممیزی ۹۶٬۰۴۲ ردیف از ۱۶ نماد داشت. بااین‌حال آخرین اسکن فرصت‌ها ۸ بازار را ارزیابی کرد و صفر فرصت واجد شرایط Paper یافت. نتایج markout پس از هزینه در نمونهٔ اخیر منفی بود و پرتفوی آزمایشی سه معاملهٔ بسته‌شده، صفر برد و زیان معادل تقریبی ۰٫۸۳۴۵ USDT داشت؛ زیان‌های USDT و تومان باید جداگانه گزارش شوند. این اعداد فقط Paper هستند، نه برداشت از حساب واقعی.
- **تصمیم اجرایی:** اجرای خودکار سفارش واقعی در هر دو کارگزاری غیرفعال می‌ماند. اولویت فنی بعدی، بازیابی و اثبات منبع قیمت داخلی مفید، سپس جمع‌آوری نمونهٔ رو به جلوی باکیفیت و ارزیابی استراتژی با کارمزد/لغزش واقعی و دادهٔ مستقل است. هیچ‌گاه برای تولید سیگنال یا سبزکردن داشبورد، فیلترهای کیفیت و ریسک تضعیف نمی‌شوند.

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
  اجرای فعلی فقط با `workflow_dispatch` از شاخهٔ `main` و توسط مالک مخزن مجاز است. این Job به GitHub Environment با نام `mofid-readonly` متصل است و فقط دو Environment Secret با نام‌های `MOFID_USERNAME` و `MOFID_PASSWORD` را می‌خواند. این مسیر فقط‌خواندنی است و هیچ سفارش واقعی ارسال نمی‌کند.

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
- The workflow requires the `mofid-readonly` GitHub Environment with `MOFID_USERNAME` and `MOFID_PASSWORD` Environment secrets. It runs only by owner-triggered `workflow_dispatch` from `main`; if the Environment or either secret is missing, it fails closed before broker login.
