import { useState, type FormEvent } from "react";
import { useCampaigns, useCreateCampaign } from "../../../api/targets";
import styles from "../Admin.module.css";

export function AdminCampaignsTab() {
  const campaignsQuery = useCampaigns();
  const createCampaign = useCreateCampaign();

  const [name, setName] = useState("");
  const [eventSummary, setEventSummary] = useState("");
  const [eventDate, setEventDate] = useState("");
  const [cashTargetInr, setCashTargetInr] = useState("");
  const [calendarLink, setCalendarLink] = useState("");
  const [error, setError] = useState<string | null>(null);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!name.trim() || !eventSummary.trim()) {
      setError("Campaign name and event summary are required.");
      return;
    }

    try {
      await createCampaign.mutateAsync({
        name: name.trim(),
        event_summary: eventSummary.trim(),
        event_date: eventDate || undefined,
        cash_target_inr: cashTargetInr ? Number(cashTargetInr) : undefined,
        calendar_link: calendarLink.trim() || undefined,
      });
      setName("");
      setEventSummary("");
      setEventDate("");
      setCashTargetInr("");
      setCalendarLink("");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create campaign.");
    }
  };

  const campaigns = campaignsQuery.data || [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
      <div className={styles.sectionCard}>
        <h2 className={styles.sectionTitle}>Campaigns</h2>
        {campaignsQuery.isLoading ? (
          <div className={styles.loading}>Loading campaigns...</div>
        ) : campaigns.length === 0 ? (
          <div className={styles.emptyState}>No campaigns yet. Create your first campaign below.</div>
        ) : (
          <div className={styles.tableWrapper}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Event Summary</th>
                  <th>Date</th>
                  <th>Target (INR)</th>
                  <th>Calendar Link</th>
                </tr>
              </thead>
              <tbody>
                {campaigns.map((c) => (
                  <tr key={c.id}>
                    <td style={{ fontWeight: 500 }}>{c.name}</td>
                    <td>{c.event_summary}</td>
                    <td>{c.event_date || "-"}</td>
                    <td>{c.cash_target_inr ? `₹${c.cash_target_inr.toLocaleString("en-IN")}` : "-"}</td>
                    <td>{c.calendar_link || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className={styles.sectionCard}>
        <h2 className={styles.sectionTitle}>Create new campaign</h2>
        {error && <div className={styles.errorBanner}>{error}</div>}
        <form onSubmit={handleCreate} className={styles.form}>
          <div className={styles.field}>
            <label htmlFor="camp-name" className={styles.label}>
              Campaign name
            </label>
            <input
              id="camp-name"
              required
              placeholder="e.g. HackTech 2026"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={styles.input}
            />
          </div>
          <div className={styles.field}>
            <label htmlFor="camp-summary" className={styles.label}>
              Event summary
            </label>
            <textarea
              id="camp-summary"
              required
              rows={2}
              placeholder="e.g. 36-hour national student hackathon with 600+ builders"
              value={eventSummary}
              onChange={(e) => setEventSummary(e.target.value)}
              className={styles.input}
            />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "var(--space-3)" }}>
            <div className={styles.field}>
              <label htmlFor="camp-date" className={styles.label}>
                Event date
              </label>
              <input
                id="camp-date"
                type="date"
                value={eventDate}
                onChange={(e) => setEventDate(e.target.value)}
                className={styles.input}
              />
            </div>
            <div className={styles.field}>
              <label htmlFor="camp-cash" className={styles.label}>
                Cash target (₹ INR)
              </label>
              <input
                id="camp-cash"
                type="number"
                min="0"
                placeholder="150000"
                value={cashTargetInr}
                onChange={(e) => setCashTargetInr(e.target.value)}
                className={styles.input}
              />
            </div>
          </div>
          <div className={styles.field}>
            <label htmlFor="camp-cal" className={styles.label}>
              Meeting booking calendar link
            </label>
            <input
              id="camp-cal"
              type="url"
              placeholder="https://cal.com/your-team/sponsor"
              value={calendarLink}
              onChange={(e) => setCalendarLink(e.target.value)}
              className={styles.input}
            />
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button
              type="submit"
              disabled={createCampaign.isPending}
              className={styles.primaryButton}
            >
              {createCampaign.isPending ? "Creating..." : "Create campaign"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

