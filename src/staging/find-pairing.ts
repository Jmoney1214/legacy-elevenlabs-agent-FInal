import { textSearch } from "../worker/lib/supabase";
import type { Env, InventoryItem } from "../worker/lib/types";

export async function findPairing(p: Record<string, unknown>, env: Env) {
  const food = typeof p.food === "string" ? p.food.trim().toLowerCase() : "";
  const drink = typeof p.drink === "string" ? p.drink.trim().toLowerCase() : "";
  const budget = p.budget === undefined ? Number.MAX_SAFE_INTEGER : p.budget;
  if ((!food === !drink) || typeof budget !== "number" || !Number.isFinite(budget) || budget <= 0)
    return { result: "Choose one food or drink and an optional positive budget." };
  const target = food || drink;
  const map = pairingMap(target, food ? "food" : "drink");
  if (!map.categories.length) return { result: "Please give a more specific pairing." };
  if (drink) return { result: "Food ideas only: " + map.suggestions.join(", ") };
  const searches = [...map.categories.map(term => ["category",term]),
    ...map.suggestions.slice(0, 3).map(term => ["description",term])];
  const rows = await Promise.all(searches.map(([field,term]) =>
    textSearch<InventoryItem>(env, "inventory", field, term, { limit: 30 })));
  const unique = new Map<string,InventoryItem>();
  for (const row of rows.flat()) {
    if (row.item_id && row.in_stock === true && row.is_allocated === false && row.qoh > 0 &&
        Number.isFinite(row.price) && row.price > 0 && row.price <= budget) unique.set(row.item_id, row);
  }
  const matches = [...unique.values()].map(item => {
    const desc = item.description.toLowerCase();
    const score = map.descriptors.filter(d => desc.includes(d)).length * 2 +
      map.suggestions.filter(s => desc.includes(s)).length * 5 + Math.min(item.qoh,10) / 10;
    return { item, score };
  }).sort((a,b) => b.score - a.score).slice(0,3);
  const lines = matches.map(({item}) =>
    item.description + " [" + item.item_id + "] $" + item.price.toFixed(2) + ". " + pairingReason(target,item.description));
  return { result: lines.join("\n") || "No verified match found in the sample." };
}

interface PairingMatch {
  categories: string[];
  suggestions: string[];
  descriptors: string[];
}

function pairingMap(target: string, type: "food" | "drink"): PairingMatch {
  const t = target.toLowerCase();

  // Food → drink
  if (type === "food") {
    if (/\b(steak|ribeye|filet|porterhouse|prime rib|brisket)\b/.test(t)) {
      return {
        categories: ["red wine", "bourbon", "rye"],
        suggestions: ["caymus", "josh cellars cabernet", "russell's reserve", "knob creek"],
        descriptors: ["cabernet", "malbec", "zinfandel", "syrah", "rye", "bourbon"],
      };
    }
    if (/\b(seafood|fish|oyster|sushi|salmon|shrimp|scallop|crab|lobster)\b/.test(t)) {
      return {
        categories: ["white wine", "sparkling", "gin"],
        suggestions: ["sauvignon blanc", "albariño", "chablis", "sancerre", "veuve clicquot"],
        descriptors: ["sauv blanc", "chablis", "albariño", "muscadet", "sake", "champagne", "prosecco"],
      };
    }
    if (/\b(spicy|thai|curry|szechuan|indian)\b/.test(t)) {
      return {
        categories: ["white wine", "rosé", "tequila"],
        suggestions: ["riesling", "gewurztraminer", "mezcal", "off-dry"],
        descriptors: ["riesling", "gewurz", "lambrusco", "mezcal"],
      };
    }
    if (/\b(cigar|cigars)\b/.test(t)) {
      return {
        categories: ["rum", "scotch", "cognac"],
        suggestions: ["aged rum", "diplomatico", "lagavulin", "louis xiii", "remy martin"],
        descriptors: ["rum", "islay", "peated", "cognac", "vsop", "xo"],
      };
    }
    if (/\b(dessert|chocolate|cake|tiramisu)\b/.test(t)) {
      return {
        categories: ["dessert wine", "port", "sparkling"],
        suggestions: ["tawny port", "moscato", "champagne", "ice wine"],
        descriptors: ["port", "tokaji", "sauternes", "moscato"],
      };
    }
    if (/\b(cheese|charcuterie|board)\b/.test(t)) {
      return {
        categories: ["red wine", "sparkling"],
        suggestions: ["pinot noir", "champagne", "tempranillo"],
        descriptors: ["pinot noir", "rioja", "champagne", "prosecco"],
      };
    }
    if (/\b(pasta|pizza|italian|tomato)\b/.test(t)) {
      return {
        categories: ["red wine"],
        suggestions: ["chianti", "sangiovese", "barolo", "nero d'avola"],
        descriptors: ["chianti", "sangiovese", "montepulciano"],
      };
    }
    if (/\b(bbq|barbecue|smoked|brisket|ribs)\b/.test(t)) {
      return {
        categories: ["bourbon", "red wine", "rye"],
        suggestions: ["bourbon", "zinfandel", "syrah"],
        descriptors: ["bourbon", "zin", "syrah", "rye"],
      };
    }
    if (/\b(holiday|thanksgiving|christmas|turkey)\b/.test(t)) {
      return {
        categories: ["red wine", "white wine", "sparkling"],
        suggestions: ["pinot noir", "viognier", "champagne"],
        descriptors: ["pinot noir", "champagne", "chardonnay"],
      };
    }
    if (/\b(date night|romantic|anniversary)\b/.test(t)) {
      return {
        categories: ["sparkling", "red wine"],
        suggestions: ["champagne", "veuve", "caymus"],
        descriptors: ["champagne", "rose", "pinot noir"],
      };
    }
  }

  // Drink → food (reverse mapping for "what should I eat with X")
  if (type === "drink") {
    if (/\b(scotch|whisky|whiskey|bourbon|rye)\b/.test(t)) {
      return {
        categories: ["chocolate", "cigar", "steak"],
        suggestions: ["dark chocolate", "ribeye", "cigar pairing"],
        descriptors: [],
      };
    }
    if (/\b(champagne|sparkling|prosecco)\b/.test(t)) {
      return {
        categories: ["seafood", "fried", "brunch"],
        suggestions: ["oysters", "fried chicken", "salmon"],
        descriptors: [],
      };
    }
    if (/\b(cabernet|malbec|zinfandel)\b/.test(t)) {
      return {
        categories: ["steak", "lamb", "burger"],
        suggestions: ["ribeye", "lamb chops"],
        descriptors: [],
      };
    }
  }

  // Fallback: gentle default
  return { categories: [], suggestions: [], descriptors: [] };
}

function pairingReason(target: string, productDesc: string): string {
  const t = target.toLowerCase();
  const p = productDesc.toLowerCase();

  if (/cabernet|malbec/.test(p) && /steak|ribeye/.test(t)) return "Soft tannin, dark fruit — classic with red meat.";
  if (/sauv|albari/.test(p) && /seafood|fish|oyster|sushi/.test(t)) return "Bright acidity cuts the richness.";
  if (/champagne|prosecco|sparkling/.test(p)) return "Bubbles reset the palate between bites.";
  if (/bourbon|rye/.test(p) && /bbq|smoked|brisket|cigar/.test(t)) return "Caramel and oak echo the smoke.";
  if (/port|tawny/.test(p) && /chocolate|dessert/.test(t)) return "Sweet matches sweet without crashing.";
  if (/pinot noir/.test(p)) return "Bright fruit, food-friendly tannin — almost universal.";
  return "Category match.";
}
