import { describe, expect, it, vi } from "vitest";
import { addDays, fmtDate, isoWeekday, timeAgo } from "@/lib/dates";

describe("dates", () => {
  it("formats a date-only value without shifting it across time zones", () => {
    expect(fmtDate("2026-03-01")).toBe("Mar 1, 2026");
    expect(fmtDate("2026-12-31")).toBe("Dec 31, 2026");
  });
  it("shows a dash when empty", () => {
    expect(fmtDate(null)).toBe("—");
  });
  it("adds days across month ends and leap years", () => {
    expect(addDays("2028-02-28", 1)).toBe("2028-02-29");
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
  });
  it("numbers weekdays from Monday", () => {
    expect(isoWeekday("2026-10-05")).toBe(0);
    expect(isoWeekday("2026-10-11")).toBe(6);
  });
  it("says how long ago something happened", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-05T12:00:00Z"));
    expect(timeAgo("2026-10-05T11:59:50Z")).toBe("just now");
    expect(timeAgo("2026-10-05T11:30:00Z")).toBe("30 min ago");
    expect(timeAgo("2026-10-05T07:00:00Z")).toBe("5 h ago");
    expect(timeAgo("2026-10-03T12:00:00Z")).toBe("2 d ago");
    vi.useRealTimers();
  });
});
