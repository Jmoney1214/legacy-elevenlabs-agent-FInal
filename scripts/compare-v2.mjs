// Run locally with Node 20+. Never imports candidate code or contacts a service.
// By default only names and file differences are printed. --bundle writes private review data.
import { readFileSync, realpathSync, statSync, mkdtempSync, writeFileSync, chmodSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL("../",import.meta.url));
const original = process.argv.slice(2).find(x => !x.startsWith("--")) || join(homedir(),"11labsvoiceagent");
const target = process.argv.slice(2).filter(x=>!x.startsWith("--"))[1] || here;
const common = ["check_inventory","lookup_customer","smart_recommend","log_caller","add_to_waitlist","update_preferences"];
const extra = ["find_pairing","request_callback","book_event_consultation","verify_age","place_order","check_order_status","schedule_pickup","send_payment_link"];
const handler = t => "src/worker/tools/" + t.replaceAll("_","-") + ".ts";
const docs = ["faq","pairing-primer","event-packages","allocated-bottles"].map(n=>"src/setup/knowledge-base/"+n+".md");
const delta = [...extra.map(handler),...docs,"migrations/005-v2-tables.sql"];
const shared = ["src/worker/index.ts","src/worker/lib/types.ts","src/worker/lib/supabase.ts",
  "src/setup/agent-config.ts","src/setup/create-agent.ts","src/setup/system-prompt.ts"];
function read(root,name) {
  try {
    const file=join(realpathSync(root), name);
    if (realpathSync(file)!==file || !statSync(file).isFile() || statSync(file).size>1_000_000) return;
    const s=readFileSync(file,"utf8");
    if(s.trim() && !s.includes("\0")) return s;
  } catch { return; }
}
function compare() {
  if(!read(original,"src/worker/index.ts")) throw Error("Missing V2 Worker. Pass the source directory as the first argument.");
  const haveTarget=!!read(target,"src/worker/index.ts");
  console.log("V2 vs target • file comparison only. No claims about deployed tools.");
  if(!haveTarget) console.log("Target checkout unavailable. Reporting V2 presence only.");
  for(const name of [...common.map(handler),...delta,...shared]) {
    const a=read(original,name),b=haveTarget&&read(target,name);
    const result=!a?"V2 missing/unreadable":!haveTarget?"V2 present":!b?"V2 only":a===b?"same":"different";
    console.log(result.padEnd(22),name);
  }
  if(!process.argv.includes("--bundle"))return;
  const files={};
  // Include reference context for signatures, never a ready-to-apply overwrite.
  for (const name of [...delta,...shared]){
    const body=read(original,name);
    if(!body)throw Error("Incomplete review set. Missing or unreadable "+name);
    if (/(?:-----BEGIN [^\n]*PRIVATE KEY|\b(?:sk_(?:live|test)_|whsec_|ghp_|github_pat_|xox[baprs]-|sb_secret_|eyJ[A-Za-z0-9_-]+\.)[\w.-]{8,}|https:\/\/hooks\.slack\.com\/services\/|(?:api[_-]?key|auth[_-]?token|secret|password)["']?\s*[:=]\s*["'][^"']{10,}["'])/i.test(body)) {
      throw Error("Possible credential in "+name+". No bundle created. Review locally.");
    }
    files[name]=body;
  }
  const folder=mkdtempSync(join(homedir(),"riley-private-review-"));
  chmodSync(folder,0o700);
  const dest=join(folder,"riley-v2-review.json");
  writeFileSync(dest,JSON.stringify({purpose:"Review only. Port selectively. Do not execute or publish.",files},null,2),
    {flag:"wx",mode:0o600});
  console.log("Local review file",dest);
  console.log("Inspect for private data and secrets before sharing. Pattern checks are incomplete. Never commit this file.");
}
try{compare()}catch(e){console.error(e.message);process.exitCode=1}
