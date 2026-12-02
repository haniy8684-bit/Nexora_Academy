"""Engineering council charter, separate from the academy's 20 operational roles."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Seat:
    title: str
    arabic: str
    reports_to: str
    stage: str
    responsibility: str
    evidence: str

    @property
    def permissions(self):
        return ("inspect", "council-dashboard", "council_scope" if self.stage == "scope" else "council_attest")


RESTRICTIONS = {
    "scope": "يحدد التكليف مرة لكل نسخة. لا يسجل نتائج الاختصاصات أو يعتمد الإصدار.",
    "engineering": "يسجل دليل اختصاصه وحده. لا يوقّع الاختبارات المستقلة أو مراجعة الشيفرة.",
    "testing": "يسجل نتيجة فحصه وحده. يعيد العيب للمنتج ولا يغيّر النسخة قيد الفحص.",
    "assurance": "يراجع تغطية الاختبارات بعد تسجيل نتائجها، ويمنع إقرار اختبار لم ينفذه صاحبه.",
    "review": "يسجل حكماً مستقلاً واحداً. لا يعدّل الشيفرة ولا يوقّع عن المراجع الآخر.",
    "audit": "يفحص سجل الأدلة بعد الحكمين، ولا يصحح المنتج أو يوقّع مكان الخبير أو المؤسس.",
    "recommend": "يوصي بعد استكمال الأدلة. لا ينشر ولا يملك صلاحية قرار المؤسس.",
    "endorse": "يرفع توصية للمؤسس بعد إدارة الإصدار. تبقى مراجعات الخبراء وقرار المؤسس واجبة.",
}

SEATS = {
    "nssec_chair": Seat("Supreme Engineering Council Chairman", "رئيس المجلس الهندسي الأعلى",
        "founder", "endorse",
        "يفصل في تعارض التوصيات ويرفع الحزمة المكتملة للمؤسس.", "توصية مبررة مرتبطة بالبصمة وقرار الإعادة عند نقص الدليل."),
    "nssec_deputy": Seat("Deputy Engineering Chairman", "نائب رئيس المجلس",
        "nssec_chair", "scope",
        "يحدد نطاق التغيير ويسند الاختصاصات بالاسم قبل قبول أي دليل.", "خطة تبين الأجزاء المتأثرة وأسباب اختيار المختصين."),
    "nssec_architect": Seat("Chief Software Architect", "كبير معماريي البرمجيات",
        "nssec_deputy", "engineering",
        "يحدد حدود المكونات وعقود الواجهات وتوافق البيانات وخيارات التراجع.", "قرار معماري يذكر البدائل وأثرها على الصيانة."),
    "nssec_python": Seat("Senior Python Engineer", "مهندس Python أول",
        "nssec_architect", "engineering",
        "ينفّذ سلوك النواة ويعالج حالات الفشل والتوافق مع الاستدعاءات القائمة.", "مرجع التغيير وكيفية التحقق من السلوك."),
    "nssec_ui": Seat("Frontend and UI Engineer", "مهندس الواجهة وتجربة الاستخدام",
        "nssec_architect", "engineering",
        "يحقق تدفق العمل العربي والإتاحة والإدخال بلوحة المفاتيح.", "مسار واجهة قابل للتكرار يثبت قابلية الاستخدام."),
    "nssec_database": Seat("Database Engineer", "مهندس قواعد البيانات",
        "nssec_architect", "engineering",
        "يضبط المعاملات والقيود وترحيل المخطط واسترداد البيانات.", "دليل ترحيل تجريبي وتحقق من سلامة البيانات."),
    "nssec_ai": Seat("Artificial Intelligence Engineer", "مهندس الذكاء الاصطناعي",
        "nssec_architect", "engineering",
        "يصف حدود النموذج أو المحاكاة ومصدر المدخلات وضوابط التقييم.", "بيان يميز المخرجات الاصطناعية ويذكر حالات الفشل."),
    "nssec_media": Seat("Cinematic and Multimedia Engineer", "مهندس السينما والوسائط المتعددة",
        "nssec_architect", "engineering",
        "يراجع سلسلة معالجة الصورة والصيغ والتزامن وحقوق الأصول.", "عينة تقنية محددة الإصدار وسجل توافق الأصول."),
    "nssec_audio": Seat("Audio Engineering Specialist", "اختصاصي هندسة الصوت",
        "nssec_architect", "engineering",
        "يضبط صيغ الصوت ووضوحه وتزامنه مع الصورة وحدود المعالجة.", "قياس على عينة مأذونة ومواضع العيوب الصوتية."),
    "nssec_cloud": Seat("Cloud Infrastructure Engineer", "مهندس البنية السحابية",
        "nssec_architect", "engineering",
        "يحدد حدود الجلسة المؤقتة ويتحقق من النسخ وبدء جلسة جديدة.", "نتيجة استعادة تميز التشغيل المحلي من السحابي."),
    "nssec_integration": Seat("Systems Integration Engineer", "مهندس تكامل الأنظمة",
        "nssec_architect", "engineering",
        "يتتبع عقود البيانات وحالات الخطأ بين المكونات.", "مصفوفة واجهات مع مثال طلب ونتيجته."),
    "nssec_cyber": Seat("Cybersecurity Engineer", "مهندس الأمن السيبراني",
        "nssec_architect", "engineering",
        "يحدد حدود الثقة ويضبط المصادقة والتفويض وحماية الأسرار.", "دليل ضبط لكل خطر ذي صلة، منزوع الأسرار."),
    "nssec_privacy": Seat("Privacy and Data Protection Engineer", "مهندس الخصوصية وحماية البيانات",
        "nssec_architect", "engineering",
        "يتتبع غرض كل حقل وحدود الوصول ومدة الاحتفاظ به.", "خريطة بيانات تبيّن الضرورة والوجهة والاحتفاظ."),
    "nssec_performance": Seat("Performance Optimization Engineer", "مهندس تحسين الأداء",
        "nssec_architect", "engineering",
        "يقيس زمن التنفيذ والذاكرة قبل التحسين وبعده على عينة موصوفة.", "قياسات بظروف قابلة للمقارنة وحدود الجهاز."),
    "nssec_unit": Seat("Unit Testing Specialist", "اختصاصي اختبارات الوحدات",
        "nssec_chair", "testing",
        "يختبر سلوك الوحدة وحالات الحدود بمعزل عن المكونات الأخرى.", "أمر قابل للتكرار ونتائج النجاح والفشل الفعلية."),
    "nssec_integration_qa": Seat("Integration Testing Specialist", "اختصاصي اختبارات التكامل",
        "nssec_chair", "testing",
        "يتحقق من سلوك المكونات عبر واجهة الاستخدام المعتادة.", "سيناريو من البداية إلى النهاية وإصدارات تبعياته."),
    "nssec_load": Seat("Load and Stress Testing Specialist", "اختصاصي اختبارات الحمل والإجهاد",
        "nssec_chair", "testing",
        "يقيس السعة بالتدرج في بيئة مأذونة وضمن سقف الجهاز.", "حجم عينة وسقف وزمن وذروة ذاكرة وشرط توقف."),
    "nssec_fault": Seat("Fault Injection Testing Specialist", "اختصاصي اختبارات الأعطال",
        "nssec_chair", "testing",
        "يحاكي انقطاعاً أو خطأ إدخال وإخراج في نسخة اختبار معزولة.", "نقطة الفشل المتوقعة ودليل اتساق الحالة بعد التعافي."),
    "nssec_adversarial": Seat("Adversarial Testing Specialist", "اختصاصي الاختبارات السلبية",
        "nssec_chair", "testing",
        "يفحص رفض المدخلات غير الصالحة والطلبات غير المأذونة باستخدام بيانات اصطناعية.", "الطلب المتوقع رفضه ونتيجته وملاحظة أي أثر جانبي."),
    "nssec_review_a": Seat("Independent Code Reviewer A", "مراجع الشيفرة المستقل أ",
        "nssec_chair", "review",
        "يفحص صحة التنفيذ والعقود واتساق التغيير مع الهدف.", "حكم مستقل يحدد المواضع المفحوصة ودليلها."),
    "nssec_review_b": Seat("Independent Code Reviewer B", "مراجع الشيفرة المستقل ب",
        "nssec_chair", "review",
        "يفحص مخاطر التراجع والسلامة وكفاية أدلة الاختبار.", "حكم ثانٍ مستقل يشرح المخاطر المتبقية."),
    "nssec_release": Seat("Release Management Director", "مدير إدارة الإصدارات",
        "nssec_chair", "recommend",
        "يطابق الإصدار بأدلة الاختبار والحكمين ويحدد خطة التراجع.", "توصية بالنسخة المحددة وطريقة استرداد النسخة السليمة."),
    "nssec_qa_director": Seat("Quality Assurance Director", "مدير ضمان الجودة",
        "nssec_chair", "assurance", "يطابق متطلبات التغيير بالاختبارات المنفذة ويحدد فجوات التغطية.",
        "خريطة تغطية وقرار معلل بشأن الفجوات والمخاطر المتبقية."),
    "nssec_documentation": Seat("Engineering Documentation Lead", "مسؤول التوثيق الهندسي",
        "nssec_deputy", "engineering", "يربط متطلبات التغيير بدليل التشغيل وسجل القرارات وخطوات التراجع.",
        "مراجع وثائق محددة الإصدار وتعليمات يمكن تتبعها."),
    "nssec_independent_audit": Seat("Independent Software Auditor", "المدقق المستقل للبرمجيات",
        "founder", "audit", "يفحص استقلال الموقّعين وتسلسل الأدلة والموافقات ويرفع اعتراضه للمؤسس.",
        "رأي تدقيقي يذكر أدلة الفحص والحالات التي تعذر التحقق منها."),
}

PROPOSED = frozenset({"nssec_qa_director", "nssec_documentation", "nssec_independent_audit"})
STAGES = ("engineering", "testing", "assurance", "review", "audit", "recommend", "endorse")
MANDATORY = frozenset(role for role, seat in SEATS.items()
                      if role not in PROPOSED and seat.stage in STAGES
                      and (seat.stage != "engineering" or role == "nssec_architect"))


def charter():
    return {role: {**asdict(seat), "permissions": seat.permissions, "restriction": RESTRICTIONS[seat.stage],
                   "proposed_title": role in PROPOSED}
            for role, seat in SEATS.items()}
