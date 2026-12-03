import { useScreen } from "@/app/useScreen";
import { useGet } from "@/api/hooks";
import { DataTable } from "@/components/ui/DataTable";
import { Badge, Card, PageHeader } from "@/components/ui/Layout";

/** SAM-246: one cut-off calendar for the rails the company uses, with the next closures. */
export function Cutoffs() {
  useScreen("cutoff-calendar", "Cut-off times");
  const { data, isLoading } = useGet<any>("/calendar/client-view");
  return (
    <div>
      <PageHeader screenId="cutoff-calendar" title="Cut-off times" subtitle="Send or approve before the cut-off to keep today's date. After it, the item moves to the next business day." />
      <Card title="Today">
        <DataTable caption="Cut-off times for your payment types" rows={data?.rails} rowKey={(r: any) => `${r.rail}-${r.label}`} loading={isLoading} emptyTitle="No cut-offs"
          columns={[{ key: "label", label: "Payment type", render: (r: any) => r.label || r.rail }, { key: "cutoff", label: "Cut-off" },
            { key: "state", label: "Now", render: (r: any) => <Badge tone={!r.open ? "bad" : r.state === "amber" ? "warn" : "ok"}>{!r.open ? "closed for today" : r.minutes_left == null ? "open all day" : `${r.minutes_left} min left`}</Badge> },
            { key: "next_business_day", label: "Next business day" }]} />
      </Card>
      {data?.next_closures?.length > 0 && <Card title="Upcoming bank closures"><p className="text-sm">{data.next_closures.join(", ")}</p></Card>}
    </div>
  );
}
