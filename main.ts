// Harbor Reversion Basket — sandbox entrypoint.
//
// The make.fun grader runs this offline with no network and no secrets.
// The only scored artifact is PREDICTED.json, the bind-by-receipt file that
// links this entry to the live predicted.gg agent racing the strategy in
// bot/bot.py. Copy it byte-for-byte to the output directory and exit 0.

import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const outputDir = process.env.MAKEFUN_OUTPUT_DIR ?? "/output";
const source = join(here, "PREDICTED.json");

// Validate the bind shape for the log; the sealed scorer re-verifies it.
// A failed local check never blocks the copy — a missing output file is
// strictly worse than a questionable one.
try {
  const bind = JSON.parse(readFileSync(source, "utf8"));
  const nonceOk = /^mf1:[a-z2-7]{40}$/.test(bind.order?.client_order_id ?? "");
  const receiptOk = typeof bind.receipt?.signature === "string"
    && bind.receipt.signature.length > 0;
  const handleOk = typeof bind.handle === "string" && bind.handle.length > 0;
  console.log(
    handleOk && nonceOk && receiptOk
      ? `bind ok: ${bind.handle}`
      : `bind check failed handle=${handleOk} nonce=${nonceOk} receipt=${receiptOk}`,
  );
} catch (err) {
  console.log("bind unreadable:", String(err));
}

// /output is a mount point in the grader: create if absent, never delete.
// The copy is verified by size afterwards so a truncated write is visible
// in the log instead of silently scoring zero.
mkdirSync(outputDir, { recursive: true });
const destination = join(outputDir, "PREDICTED.json");
copyFileSync(source, destination);
const written = readFileSync(destination, "utf8");
JSON.parse(written);
console.log(`PREDICTED.json -> ${destination} (${written.length} bytes, parses)`);
