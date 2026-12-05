import type { Delivery } from "./api";

// Countries a parcel is sent to. Georgia first; then where Georgian buyers' transport companies keep
// warehouses (USA, China, UK, Germany, Turkey…), then the rest. Codes are ISO 3166-1 alpha-2.
export const COUNTRIES: [string, string][] = [
  ["GE", "საქართველო"],
  ["US", "აშშ"],
  ["CN", "ჩინეთი"],
  ["GB", "დიდი ბრიტანეთი"],
  ["DE", "გერმანია"],
  ["TR", "თურქეთი"],
  ["IT", "იტალია"],
  ["FR", "საფრანგეთი"],
  ["ES", "ესპანეთი"],
  ["PL", "პოლონეთი"],
  ["NL", "ნიდერლანდები"],
  ["GR", "საბერძნეთი"],
  ["AE", "არაბთა გაერთიანებული საამიროები"],
  ["JP", "იაპონია"],
  ["KR", "სამხრეთ კორეა"],
  ["HK", "ჰონკონგი"],
  ["IN", "ინდოეთი"],
  ["IL", "ისრაელი"],
  ["CA", "კანადა"],
  ["AT", "ავსტრია"],
  ["BE", "ბელგია"],
  ["CH", "შვეიცარია"],
  ["CZ", "ჩეხეთი"],
  ["SE", "შვედეთი"],
  ["LT", "ლიეტუვა"],
  ["LV", "ლატვია"],
  ["EE", "ესტონეთი"],
  ["UA", "უკრაინა"],
  ["AM", "სომხეთი"],
  ["AZ", "აზერბაიჯანი"],
];

export const COUNTRY: Record<string, string> = Object.fromEntries(COUNTRIES);
export const countryName = (code: string) => COUNTRY[code] ?? code;

export const GEORGIAN_CITIES = ["თბილისი", "ბათუმი", "ქუთაისი", "რუსთავი", "ზუგდიდი", "გორი", "ფოთი", "თელავი", "ხაშური", "სამტრედია", "ზესტაფონი", "მცხეთა", "ბორჯომი", "ახალციხე", "ოზურგეთი"];

/** One line for a person: street first, the country only when it is not Georgia. */
export function addressText(d: Pick<Delivery, "line1" | "line2" | "city" | "region" | "postal_code" | "country">) {
  const place = [d.city, [d.region, d.postal_code].filter(Boolean).join(" ")].filter(Boolean).join(", ");
  return [d.line1, d.line2, place, d.country !== "GE" ? countryName(d.country) : ""].filter(Boolean).join(", ");
}
