import type { DetectedBottle } from "../types/api";

const USD_TO_INR_RATE = 85;
const GBP_TO_INR_RATE = 108;

const INR_FORMATTER = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
});

export function roundInrDisplay(amount: number): number {
  if (!Number.isFinite(amount) || amount <= 0) return 0;
  if (amount >= 1000) {
    return Math.round(amount / 100) * 100;
  }
  return Math.max(100, Math.round(amount / 50) * 50);
}

export function formatInr(amount: number): string {
  if (!Number.isFinite(amount) || amount <= 0) return "₹0";
  return `₹${INR_FORMATTER.format(Math.round(amount))}`;
}

export function formatTargetPriceInr(amount: number | null | undefined): string | null {
  if (amount == null || !Number.isFinite(amount) || amount <= 0) return null;
  return formatInr(amount);
}

/**
 * Normalize any bottle price (INR, legacy cached USD `$`, legacy cached GBP `£`, or numeric `avg_price_usd`)
 * into a clean Global/Duty-Free equivalent Indian Rupee (`₹`) label with Indian digit grouping.
 */
export function formatBottlePriceInr(
  bottle: Pick<DetectedBottle, "price_range" | "avg_price_usd">
): string | null {
  const raw = bottle.price_range?.trim();

  if (raw) {
    const isAuction = /\bauction\b/i.test(raw);
    const suffix = isAuction ? " auction" : "";
    const nums = Array.from(raw.matchAll(/\d[\d,]*(?:\.\d+)?/g))
      .map((m) => Number(m[0].replace(/,/g, "")))
      .filter((n) => Number.isFinite(n) && n > 0);

    // Already in Rupees — normalize spacing & grouping cleanly
    if (/[₹]|\bINR\b|\bRs\.?\b/i.test(raw)) {
      if (nums.length >= 2) {
        return `${formatInr(nums[0])} – ${formatInr(nums[1])}${suffix}`;
      }
      if (nums.length === 1) {
        const approx = raw.startsWith("~") ? "~" : "";
        return `${approx}${formatInr(nums[0])}${suffix}`;
      }
      return raw;
    }

    // Legacy cached GBP (£) -> INR
    if (/[£]|\bGBP\b/i.test(raw) && nums.length > 0) {
      if (nums.length >= 2) {
        const lo = roundInrDisplay(nums[0] * GBP_TO_INR_RATE);
        const hi = roundInrDisplay(nums[1] * GBP_TO_INR_RATE);
        return lo === hi
          ? `~${formatInr(lo)}${suffix}`
          : `${formatInr(lo)} – ${formatInr(hi)}${suffix}`;
      }
      return `~${formatInr(roundInrDisplay(nums[0] * GBP_TO_INR_RATE))}${suffix}`;
    }

    // Legacy cached USD ($) -> INR
    if (/[$]|\bUSD\b/i.test(raw) && nums.length > 0) {
      if (nums.length >= 2) {
        const lo = roundInrDisplay(nums[0] * USD_TO_INR_RATE);
        const hi = roundInrDisplay(nums[1] * USD_TO_INR_RATE);
        return lo === hi
          ? `~${formatInr(lo)}${suffix}`
          : `${formatInr(lo)} – ${formatInr(hi)}${suffix}`;
      }
      return `~${formatInr(roundInrDisplay(nums[0] * USD_TO_INR_RATE))}${suffix}`;
    }
  }

  if (bottle.avg_price_usd != null && Number.isFinite(bottle.avg_price_usd) && bottle.avg_price_usd > 0) {
    return `~${formatInr(roundInrDisplay(bottle.avg_price_usd * USD_TO_INR_RATE))}`;
  }

  return null;
}
