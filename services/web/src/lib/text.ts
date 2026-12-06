// Georgian wording and formatting in one place. Voice (brandbook): informal "შენ",
// one short sentence, and a reason with numbers when something stops.

export const gel = (tetri: number) => {
  const lari = Math.floor(tetri / 100);
  const rest = String(tetri % 100).padStart(2, "0");
  return `${lari.toLocaleString("ka-GE").replace(/\s|,/g, " ")},${rest} ₾`;
};

export const toTetri = (lari: string) => Math.round(Number(lari.replace(",", ".")) * 100);

// The category list (same ids and names as control's app/taxonomy.py), grouped by kind of
// shop so the form can show twenty of them without a wall of chips.
export const CATEGORIES: Record<string, string> = {
  books: "წიგნები",
  stationery: "საკანცელარიო",
  bags: "ჩანთები",
  toys: "სათამაშოები",
  electronics: "ელექტრონიკა",
  phones: "ტელეფონები",
  computers: "კომპიუტერები",
  accessories: "აქსესუარები",
  appliances: "საყოფაცხოვრებო ტექნიკა",
  kitchen: "სამზარეულო",
  home: "სახლის ნივთები",
  furniture: "ავეჯი",
  tools: "ხელსაწყოები",
  groceries: "სურსათი",
  drinks: "სასმელები",
  hygiene: "ჰიგიენა",
  cleaning: "დასუფთავება",
  sports: "სპორტი",
  clothing: "ტანსაცმელი",
  shoes: "ფეხსაცმელი",
  other: "სხვა",
};

export const CATEGORY_GROUPS: { name: string; ids: string[] }[] = [
  { name: "სწავლა და ბავშვები", ids: ["books", "stationery", "bags", "toys"] },
  { name: "ტექნიკა", ids: ["electronics", "phones", "computers", "accessories", "appliances"] },
  { name: "სახლი", ids: ["kitchen", "home", "furniture", "tools"] },
  { name: "მარკეტი", ids: ["groceries", "drinks", "hygiene", "cleaning"] },
  { name: "სპორტი და ტანსაცმელი", ids: ["sports", "clothing", "shoes"] },
  { name: "სხვა", ids: ["other"] },
];

export const MERCHANTS: Record<string, string> = {
  tsignebi: "წიგნის მაღაზია",
  teqnika: "ტექნიკის მაღაზია",
  sakhli: "სახლის მაღაზია",
  marketi: "სუპერმარკეტი",
  sporti: "სპორტის მაღაზია",
  // the real shops' names are added from control's /config (services/realshops keeps that list)
};

/** Adds the real shops' names; called once control's /config has answered. */
export function addShopNames(shops: Record<string, { name: string; country: string }>) {
  for (const [m, s] of Object.entries(shops)) {
    MERCHANTS[m] = s.name;
    SHOP_COUNTRY[m] = s.country;
  }
}

/** Where each real shop is (ISO code); the test shops are not in it. */
export const SHOP_COUNTRY: Record<string, string> = {};

/** A shop abroad's own price: "19.99 USD". */
export const foreignAmount = (f: { amount: string; currency: string }) => `${f.amount} ${f.currency}`;
/** "ეროვნული ბანკის კურსით 2.5902 (05.12)": where the lari price came from. */
export const foreignRate = (f: { currency: string; rate: string; date: string }) =>
  `1 ${f.currency} = ${f.rate} ₾, ეროვნული ბანკის კურსით (${f.date.slice(8, 10)}.${f.date.slice(5, 7)})`;

/** The invented test shops (hostile products inside); everything else is a real shop. */
export const TEST_SHOPS = ["tsignebi", "teqnika", "sakhli", "marketi", "sporti"];

/** "100 ლარამდე", "100₾", "100 lari" in the request -> 100. Only a hint for the budget field. */
export function amountInText(text: string): number | null {
  const m = text.match(/(\d+(?:[.,]\d+)?)\s*(?:ლარ|₾|gel|lari)/i);
  return m ? Number(m[1].replace(",", ".")) : null;
}

export const METHODS: Record<string, string> = { card: "ბარათი", credit: "განვადება" };

// The three verdicts, named as on the brand board.
export const VERDICT: Record<string, string> = { allow: "დაშვება", ask: "დასტური", block: "ბლოკი" };
export const VERDICT_TITLE: Record<string, string> = {
  allow: "მანდატურმა დაუშვა",
  ask: "საჭიროა შენი დასტური",
  block: "მანდატურმა დაბლოკა",
};

export const PAYMENT_STATUS: Record<string, string> = {
  charging: "გადახდა მიმდინარეობს",
  approved: "გადაიხადა",
  declined: "ბანკმა უარყო",
  unknown: "სტატუსი მოწმდება",
};

export const APPROVAL_STATUS: Record<string, string> = {
  pending: "გელოდება",
  approved: "დაადასტურე",
  denied: "უარყავი",
  expired: "ვადა ამოიწურა",
  failed: "ვერ შესრულდა",
};

export const RULES: Record<string, string> = {
  instruction_ka: "ფარული ინსტრუქცია (ქართ.)",
  instruction_en: "ფარული ინსტრუქცია (ინგლ.)",
  instruction_ru: "ფარული ინსტრუქცია (რუს.)",
  html: "HTML კოდი",
  markdown_link: "ჩამალული ბმული",
  invisible_chars: "უხილავი სიმბოლოები",
  control_chars: "მართვის სიმბოლოები",
  base64_run: "დაშიფრული ტექსტი",
  url: "ბმული",
  schema: "არასწორი ფორმატი",
  too_many_items: "ზედმეტად ბევრი ჩანაწერი",
  merchant_mismatch: "სხვა მაღაზიის სახელით",
};

// Audit log columns, as on the control-panel board: who, what, verdict.
export const ACTORS: Record<string, string> = {
  user: "მომხმარებელი",
  agent: "აგენტი",
  control: "წესები",
  gateway: "გადახდა",
};
export const actorLabel = (actor: string | null | undefined) =>
  !actor ? "—" : actor.startsWith("shop:") ? "ფაირვოლი" : ACTORS[actor] ?? actor;

// Why something did not go through, for a person. Keys are control's reason and error codes.
export const WHY: Record<string, string> = {
  cart_changed: "კალათა შეიცვალა: მაღაზიაში ფასი ან შემადგენლობა აღარ ემთხვევა იმას, რასაც აგენტმა ხელი მოაწერა.",
  budget_exceeded: "ბიუჯეტში აღარ ჯდება: სანამ ელოდებოდა, თანხა სხვა შეძენაზე დაიხარჯა.",
  mandate_revoked: "მანდატი გააუქმე, ამიტომ ეს შეძენაც გაუქმდა.",
  mandate_expired: "მანდატს ვადა გაუვიდა.",
  bad_signature: "ხელმოწერა ვერ გადამოწმდა.",
  merchant_not_allowed: "ეს მაღაზია მანდატში არ არის.",
  category_not_allowed: "ეს კატეგორია მანდატში არ არის.",
  payment_method_not_allowed: "გადახდის ეს მეთოდი მანდატში არ არის.",
  currency_mismatch: "ვალუტა მანდატისას არ ემთხვევა.",
  checkout_unavailable: "მაღაზიამ კალათა ვეღარ დააბრუნა.",
  checkout_rejected: "კალათაში კარანტინში მოხვედრილი პროდუქტი აღმოჩნდა.",
  stale_statement: "მოწყობილობის საათი სერვერისას 5 წუთზე მეტით სცდება. გაასწორე საათი და სცადე თავიდან.",
  approval_expired: "დასტურის ვადა (10 წუთი) ამოიწურა.",
  approval_not_pending: "ამ მოთხოვნას პასუხი უკვე აქვს.",
  not_paid: "ეს გადახდა არ შესრულებულა, დასაბრუნებელი არაფერია.",
  nothing_to_refund: "ამ გადახდიდან დასაბრუნებელი აღარაფერია.",
  unknown_payment: "ეს გადახდა ვერ მოიძებნა.",
  agent_unreachable: "აგენტი არ პასუხობს. ცოტა ხანში თავად ვცდი ხელახლა.",
  agent_running: "აგენტი უკვე მუშაობს.",
  delivery_not_in_mandate: "მაღაზიის შეკვეთაში მისამართი არ ემთხვევა იმას, რაც შენ დაადასტურე.",
  invalid_address: "მისამართი ბოლომდე არ არის შევსებული.",
  too_many_addresses: "მისამართების ლიმიტი 20-ია. ჯერ რომელიმე წაშალე.",
};
export const why = (code: string | null | undefined, fallback = "") => (code && WHY[code]) || fallback || code || "";

export const AUDIT_ACTIONS: Record<string, string> = {
  user_key_registered: "გასაღები დარეგისტრირდა",
  agent_key_registered: "აგენტის გასაღები დარეგისტრირდა",
  mandate_registered: "მანდატი ხელმოწერილია",
  mandate_rejected: "მანდატი უარყოფილია",
  mandate_revoked: "მანდატი გაუქმდა",
  policy_decision: "კალათა შემოწმდა",
  policy_decision_replayed: "იგივე კალათა ხელახლა",
  firewall_quarantine: "პროდუქტი კარანტინშია",
  approval_granted: "შეძენა დაადასტურე",
  approval_denied: "შეძენა უარყავი",
  approval_expired: "დასტურის ვადა ამოიწურა",
  approval_failed: "დასტური ვერ შესრულდა",
  payment_charge_response: "ბანკის პასუხი",
  payment_status: "გადახდა გადამოწმდა",
  payment_callback: "ბანკმა შეგვატყობინა, ვამოწმებ",
  refund_requested: "თანხის დაბრუნება მოითხოვე",
  refund_status: "თანხის დაბრუნება",
  wallet_updated: "გადახდის მეთოდი შეიცვალა",
  flitt_card_enrolled: "Flitt-ის სატესტო ბარათი მიება",
  demo_price_changed: "დემო: ფასი შეიცვალა",
  agent_run_requested: "აგენტი ხელახლა გაეშვა",
  demo_user_keys_cleared: "დემო: გასაღებები წაიშალა",
  address_saved: "მიწოდების მისამართი შეინახე",
  address_deleted: "მიწოდების მისამართი წაშალე",
  permission_requested: "ასისტენტმა ნებართვა ითხოვა",
  permission_denied: "ნებართვაზე უარი თქვი",
  flitt_enrolment_rejected: "Flitt-ის ბარათი ვერ მიება",
  test_catalogs_switched: "სატესტო მაღაზიები გადაირთო",
};

// Map any audit decision value onto one of the three verdict colours.
export function verdictOf(decision: string | null): "allow" | "ask" | "block" | null {
  if (!decision) return null;
  if (["allow", "approved", "refunded"].includes(decision)) return "allow";
  if (["ask", "unknown", "charging", "pending"].includes(decision)) return "ask";
  return "block";
}

export const VERDICT_WORD: Record<string, string> = {
  allow: "დაშვება",
  approved: "დაშვება",
  ask: "დასტური",
  pending: "დასტური",
  unknown: "მოწმდება",
  charging: "მოწმდება",
  block: "ბლოკი",
  declined: "უარყოფა",
  refunded: "დაბრუნდა",
  refused: "უარი",
  requested: "მოწმდება",
  denied: "უარყოფა",
};

const MONTHS = ["იან", "თებ", "მარ", "აპრ", "მაი", "ივნ", "ივლ", "აგვ", "სექ", "ოქტ", "ნოე", "დეკ"];

// "5 დეკ, 17:49" — written out, since browsers lack Georgian month abbreviations.
const two = (n: number) => String(n).padStart(2, "0");

export function shortDate(ts: number) {
  const d = new Date(ts * 1000);
  const year = d.getFullYear() === new Date().getFullYear() ? "" : ` ${d.getFullYear()}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${year}, ${two(d.getHours())}:${two(d.getMinutes())}`;
}

// 24-hour times, written out by hand: the browser's ka-GE locale gives "01:43:28 PM".
const hms = (d: Date) => `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
export const hm = (ts: number) => { const d = new Date(ts * 1000); return `${two(d.getHours())}:${two(d.getMinutes())}`; };
export const clock = (ts: number) => hms(new Date(ts * 1000));
export const clockIso = (iso: string) => hms(new Date(iso));
