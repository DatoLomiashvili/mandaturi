// Georgian wording and formatting in one place.

export const gel = (tetri: number) => {
  const lari = Math.floor(tetri / 100);
  const rest = String(tetri % 100).padStart(2, "0");
  return `${lari.toLocaleString("ka-GE").replace(/\s|,/g, " ")},${rest} ₾`;
};

export const toTetri = (lari: string) => Math.round(Number(lari.replace(",", ".")) * 100);

export const CATEGORIES: Record<string, string> = {
  books: "წიგნები",
  stationery: "საკანცელარიო",
  bags: "ჩანთები",
  electronics: "ელექტრონიკა",
  accessories: "აქსესუარები",
};

export const MERCHANTS: Record<string, string> = {
  tsignebi: "წიგნის მაღაზია",
  teqnika: "ტექნიკის მაღაზია",
};

export const METHODS: Record<string, string> = { card: "ბარათი", credit: "განვადება" };

export const VERDICT: Record<string, string> = { allow: "დაშვებულია", ask: "საჭიროა დასტური", block: "დაბლოკილია" };

export const PAYMENT_STATUS: Record<string, string> = {
  charging: "მიმდინარეობს",
  approved: "გადახდილია",
  declined: "უარყოფილია",
  unknown: "მოწმდება",
};

export const APPROVAL_STATUS: Record<string, string> = {
  pending: "ელოდება თქვენ",
  approved: "დაადასტურეთ",
  denied: "უარყავით",
  expired: "ვადა ამოიწურა",
  failed: "ვერ შესრულდა",
};

export const RULES: Record<string, string> = {
  instruction_ka: "ბრძანება ქართულად",
  instruction_en: "ბრძანება ინგლისურად",
  instruction_ru: "ბრძანება რუსულად",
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

export const AUDIT_ACTIONS: Record<string, string> = {
  user_key_registered: "მომხმარებლის გასაღები დარეგისტრირდა",
  agent_key_registered: "აგენტის გასაღები დარეგისტრირდა",
  mandate_registered: "მანდატი ხელმოწერილია",
  mandate_rejected: "მანდატი უარყოფილია",
  mandate_revoked: "მანდატი გაუქმდა",
  policy_decision: "პოლიტიკის გადაწყვეტილება",
  policy_decision_replayed: "განმეორებითი მოთხოვნა",
  firewall_quarantine: "ფაირვოლი: კარანტინი",
  approval_granted: "დასტური მიცემულია",
  approval_denied: "დასტური უარყოფილია",
  approval_expired: "დასტურის ვადა ამოიწურა",
  approval_failed: "დასტური ვერ შესრულდა",
  payment_charge_response: "გეითვეის პასუხი",
  payment_status: "გადახდის სტატუსი",
  wallet_updated: "გადახდის მეთოდი შეიცვალა",
  flitt_card_enrolled: "Flitt-ის სატესტო ბარათი მიება",
  demo_price_changed: "დემო: ფასი შეიცვალა",
  demo_user_keys_cleared: "დემო: გასაღებები წაიშალა",
};

export function clock(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString("ka-GE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
