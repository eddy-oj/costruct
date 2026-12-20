import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  type PlatformUser,
  type SupportTicket,
} from "./api";
import "./AdminConsole.css";
import { AdminShell, AdminViewStateProvider, AdminQueryState, useAdminLocation, useAdminDraft, confirmAdminLeave, type AdminGroup } from "./admin/AdminShell";
import { AdminRecordDialog } from "./admin/AdminRecordDialog";
import { AdminAIControlPlane } from "./AdminAIControlPlane";
import { AdminAccounts } from "./AdminAccounts";
import { AdminSiteTraffic } from "./AdminSiteTraffic";

const adminGroups: AdminGroup[] = [
  { label: 'Overview', pages: [{ id: 'admin-overview', label: 'Overview', description: 'A clear view of your platform and what needs attention.' }] },
  { label: 'Accounts', pages: [
    { id: 'admin-access', label: 'Organisations', description: 'People, access, plans and prepaid AI credit.' },
    { id: 'admin-access/users', label: 'Platform users', description: 'Find people and manage their platform access.' },
  ] },
  { label: 'AI', pages: [
    { id: 'admin-ai/providers', label: 'Providers', description: 'Connection status and approved defaults for each AI provider.' },
    { id: 'admin-ai/models', label: 'Models', description: 'Review availability and pricing before approving a model.' },
    { id: 'admin-ai/policy', label: 'AI policy', description: 'Set platform limits and organisation credential policy.' },
    { id: 'admin-ai/specialists', label: 'Specialists', description: 'Choose when a specialist should override the chat’s model.' },
    { id: 'admin-ai/usage', label: 'Usage & costs', description: 'Track usage, spending and provider reconciliation.' },
  ] },
  { label: 'Data', pages: [{ id: 'admin-data', label: 'Data objects', description: 'Inspect platform records and their permitted actions.' }] },
  { label: 'Operations', pages: [
    { id: 'admin-operations', label: 'Health', description: 'Component availability, queues and worker capacity.' },
    { id: 'admin-operations/analytics', label: 'Analytics', description: 'Every visitor with IP address and privacy choice, sign-ups, and consented product events.' },
    { id: 'admin-operations/events', label: 'Audit events', description: 'The most recent platform administration activity.' },
  ] },
  { label: 'Service', pages: [
    { id: 'admin-service', label: 'Support', description: 'Review requests, assign owners and follow each case.' },
    { id: 'admin-service/privacy', label: 'Privacy requests', description: 'Track data-rights requests and their resolution.' },
    { id: 'admin-service/billing', label: 'Billing diagnostics', description: 'Review billing webhook processing and failures.' },
  ] },
];

const supportEventLabels: Record<
  SupportTicket["events"][number]["event_type"],
  string
> = {
  created: "Case opened",
  comment: "Message added",
  status_changed: "Status updated",
  priority_changed: "Priority updated",
  assignment_changed: "Owner updated",
};

const supportEventIcons: Record<
  SupportTicket["events"][number]["event_type"],
  string
> = {
  created: "+",
  comment: "↗",
  status_changed: "◎",
  priority_changed: "!",
  assignment_changed: "→",
};

function formatSupportDate(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function AdminSupportTicketDialog({
  ticket,
  currentUserId,
  assignees,
  assigneesLoading,
  assigneesError,
  busy,
  error,
  onClose,
  onPatch,
  onComment,
}: {
  ticket: SupportTicket;
  currentUserId: string;
  assignees: PlatformUser[];
  assigneesLoading: boolean;
  assigneesError: boolean;
  busy: boolean;
  error: string;
  onClose: () => void;
  onPatch: (patch: {
    status?: SupportTicket["status"];
    priority?: SupportTicket["priority"];
    assigned_to_id?: string | null;
  }) => void;
  onComment: (message: string, emailRequester: boolean) => Promise<unknown>;
}) {
  const replyDraft = useAdminDraft();
  const dialogRef = useRef<HTMLElement>(null);
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  const [reply, setReply] = useState("");
  const [emailRequester, setEmailRequester] = useState(true);
  onCloseRef.current = () => { if (!replyDraft.dirty || window.confirm("Discard your unsent reply?")) onClose(); };
  busyRef.current = busy;

  useEffect(() => {
    const dialog = dialogRef.current;
    const previouslyFocused =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    dialog?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busyRef.current) {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !dialog) return;
      const controls = Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter(
        (element) =>
          !element.hidden && element.getAttribute("aria-hidden") !== "true",
      );
      const first = controls[0];
      const last = controls.at(-1);
      if (!first || !last) {
        event.preventDefault();
        dialog.focus();
      } else if (
        event.shiftKey &&
        (document.activeElement === first || document.activeElement === dialog)
      ) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      previouslyFocused?.focus();
    };
  }, []);

  const submitReply = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const message = reply.trim();
    if (!message || busy || ticket.status === "closed") return;
    try {
      await onComment(message, emailRequester);
      setReply(""); replyDraft.markClean();
    } catch {
      // The mutation error is rendered below the composer with retry context.
    }
  };
  const events = [...ticket.events].reverse();
  const assignedToCurrentUser = ticket.assigned_to_id === currentUserId;
  const assignedUserIsAvailable = assignees.some(
    (user) => user.id === ticket.assigned_to_id,
  );

  return (
    <div
      className="admin-ticket-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onCloseRef.current();
      }}
    >
      <section
        ref={dialogRef}
        className="admin-ticket-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="admin-ticket-title"
        aria-describedby="admin-ticket-description"
        aria-busy={busy}
        tabIndex={-1}
      >
        <header className="admin-ticket-dialog__header">
          <div>
            <small>Support case · #{ticket.id.slice(0, 8)}</small>
            <h2 id="admin-ticket-title">{ticket.subject}</h2>
            <p id="admin-ticket-description">
              Review the request, follow the conversation, and choose the next
              clear action.
            </p>
          </div>
          <div className="admin-ticket-dialog__header-actions">
            <span
              className={`admin-ticket-badge admin-ticket-badge--${ticket.priority}`}
            >
              {ticket.priority} priority
            </span>
            <span
              className={`admin-ticket-badge admin-ticket-badge--${ticket.status}`}
            >
              {ticket.status.replaceAll("_", " ")}
            </span>
            <button
              type="button"
              aria-label="Close support ticket"
              disabled={busy}
              onClick={() => onCloseRef.current()}
            >
              ×
            </button>
          </div>
        </header>
        <div className="admin-ticket-dialog__body">
          <div className="admin-ticket-dialog__main">
            <section className="admin-ticket-request">
              <header>
                <div>
                  <small>Original request</small>
                  <h3>What the requester needs</h3>
                </div>
                <time dateTime={ticket.created_at}>
                  {formatSupportDate(ticket.created_at)}
                </time>
              </header>
              <p>{ticket.description}</p>
            </section>
            <section className="admin-ticket-history" aria-label="Case history">
              <header>
                <div>
                  <small>Activity</small>
                  <h3>Case history</h3>
                </div>
                <span>
                  {ticket.events.length} update
                  {ticket.events.length === 1 ? "" : "s"}
                </span>
              </header>
              {events.length ? (
                <ol>
                  {events.map((item) => (
                    <li
                      key={item.id}
                      className={`admin-ticket-event admin-ticket-event--${item.event_type}`}
                    >
                      <i aria-hidden="true">
                        {supportEventIcons[item.event_type]}
                      </i>
                      <div>
                        <header>
                          <strong>{supportEventLabels[item.event_type]}</strong>
                          <time dateTime={item.created_at}>
                            {formatSupportDate(item.created_at)}
                          </time>
                        </header>
                        <p>{item.message || supportEventLabels[item.event_type]}</p>
                        <small>{item.actor_name}</small>
                      </div>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="admin-ticket-history__empty">
                  No recorded updates yet. The original request is ready for
                  triage.
                </p>
              )}
            </section>
            <form className="admin-ticket-reply" {...replyDraft.draftProps} onSubmit={submitReply}>
              <label htmlFor="admin-ticket-reply">
                Reply to requester
                <small>
                  This update becomes part of the case history visible to the
                  requester.
                </small>
              </label>
              <textarea
                id="admin-ticket-reply"
                aria-label="Reply to requester"
                value={reply}
                disabled={busy || ticket.status === "closed"}
                onChange={(event) => setReply(event.target.value)}
                rows={4}
                maxLength={10_000}
                placeholder={
                  ticket.status === "closed"
                    ? "Reopen this case before adding another update."
                    : "Share an update, ask a question, or confirm the resolution…"
                }
              />
              <div className="admin-ticket-reply__email">
                <label>
                  <input
                    type="checkbox"
                    checked={emailRequester}
                    disabled={busy || ticket.status === "closed"}
                    onChange={(event) => setEmailRequester(event.target.checked)}
                  />
                  Email requester
                </label>
                <small>
                  The response remains visible in the case history either way.
                </small>
              </div>
              <footer>
                <span>
                  {ticket.status === "waiting_on_requester"
                    ? "The requester is expected to respond next."
                    : "Keep the next step specific and easy to act on."}
                </span>
                <button
                  type="submit"
                  disabled={
                    busy || !reply.trim() || ticket.status === "closed"
                  }
                >
                  {busy ? "Saving…" : "Send update"}
                </button>
              </footer>
              {error && <p role="alert">{error}</p>}
            </form>
          </div>
          <aside className="admin-ticket-dialog__sidebar">
            <section className="admin-ticket-contact">
              <small>Requester</small>
              <strong>{ticket.requester_email}</strong>
              <dl>
                <div>
                  <dt>Opened</dt>
                  <dd>{formatSupportDate(ticket.created_at)}</dd>
                </div>
                <div>
                  <dt>Last updated</dt>
                  <dd>{formatSupportDate(ticket.updated_at)}</dd>
                </div>
              </dl>
            </section>
            <section className="admin-ticket-workflow">
              <header>
                <small>Workflow</small>
                <h3>Manage this case</h3>
              </header>
              <label>
                Status
                <select
                  aria-label="Ticket status"
                  value={ticket.status}
                  disabled={busy}
                  onChange={(event) =>
                    onPatch({
                      status: event.target.value as SupportTicket["status"],
                    })
                  }
                >
                  <option value="open">Open</option>
                  <option value="in_progress">In progress</option>
                  <option value="waiting_on_requester">
                    Waiting on requester
                  </option>
                  <option value="resolved">Resolved</option>
                  <option value="closed">Closed</option>
                </select>
              </label>
              <label>
                Priority
                <select
                  aria-label="Ticket priority"
                  value={ticket.priority}
                  disabled={busy}
                  onChange={(event) =>
                    onPatch({
                      priority: event.target.value as SupportTicket["priority"],
                    })
                  }
                >
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                  <option value="urgent">Urgent</option>
                </select>
              </label>
              <div className="admin-ticket-owner">
                <label>
                  Case owner
                  <select
                    aria-label="Ticket owner"
                    value={ticket.assigned_to_id ?? ""}
                    disabled={busy || assigneesLoading || assigneesError}
                    onChange={(event) =>
                      onPatch({ assigned_to_id: event.target.value || null })
                    }
                  >
                    <option value="">Unassigned</option>
                    {ticket.assigned_to_id && !assignedUserIsAvailable && (
                      <option value={ticket.assigned_to_id}>
                        Current owner (unavailable)
                      </option>
                    )}
                    {assignees.map((user) => (
                      <option key={user.id} value={user.id}>
                        {user.display_name}
                        {user.id === currentUserId ? " (you)" : ""} · {user.email}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="admin-ticket-owner__summary">
                  <span>
                    {assigneesLoading
                      ? "Loading eligible owners…"
                      : assigneesError
                        ? "Owner list unavailable"
                        : assignedToCurrentUser
                          ? "You currently own this case."
                          : "Choose any active user to take the next step."}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onPatch({
                        assigned_to_id: assignedToCurrentUser
                          ? null
                          : currentUserId,
                      })
                    }
                  >
                    {assignedToCurrentUser ? "Unassign case" : "Assign to me"}
                  </button>
                </div>
              </div>
              <p className="admin-ticket-workflow__hint">
                {ticket.status === "open" &&
                  "New or reopened. Assign an owner and begin triage."}
                {ticket.status === "in_progress" &&
                  "Work is underway. Share progress when the next step is clear."}
                {ticket.status === "waiting_on_requester" &&
                  "A question is with the requester. Their reply will reopen the case."}
                {ticket.status === "resolved" &&
                  "The issue is complete. Close it after the requester has had time to review."}
                {ticket.status === "closed" &&
                  "This case is locked. Reopen it to continue the conversation."}
              </p>
            </section>
          </aside>
        </div>
      </section>
    </div>
  );
}

function AdminWorkspace({
  currentUserId,
  onBack,
}: {
  currentUserId: string;
  onBack: () => void;
}) {
  const { page, navigate } = useAdminLocation(adminGroups, { 'admin-ai': 'admin-ai/providers' });
  const dataDraft = useAdminDraft();
  const [editingData, setEditingData] = useState(false);
  const [record, setRecord] = useState<Record<string, unknown> | null>(null);
  const queryClient = useQueryClient();
  const [webhookStatus, setWebhookStatus] = useState("");
  const [supportStatus, setSupportStatus] = useState("");
  const [privacyStatus, setPrivacyStatus] = useState("");
  const [selectedSupportTicket, setSelectedSupportTicket] =
    useState<SupportTicket | null>(null);
  const [dataObjectKey, setDataObjectKey] = useState("users");
  const [dataObjectQuery, setDataObjectQuery] = useState("");
  const [dataObjectOffset, setDataObjectOffset] = useState(0);
  const [dataMutationRowId, setDataMutationRowId] = useState("");
  const [dataMutationValues, setDataMutationValues] = useState("{}");
  const [dataMutationError, setDataMutationError] = useState("");
  const overview = useQuery({
    queryKey: ["admin-overview"],
    queryFn: api.adminOverview,
    enabled: page === "admin-overview" || page === "admin-operations/events",
  });
  const operations = useQuery({
    queryKey: ["admin-operations-health"],
    queryFn: api.adminOperationsHealth,
    enabled: page === "admin-operations",
    refetchInterval: 30_000,
  });
  const analytics = useQuery({
    queryKey: ["admin-analytics-summary"],
    queryFn: api.adminAnalyticsSummary,
    enabled: page === "admin-operations/analytics",
  });
  const supportAssignees = useQuery({
    queryKey: ["admin-users", "support-assignees", "active-users"],
    queryFn: () => api.adminUsers(),
    enabled: !!selectedSupportTicket,
    select: (platformUsers) =>
      platformUsers.filter((user) => user.is_active),
  });
  const webhooks = useQuery({
    queryKey: ["admin-billing-webhooks", webhookStatus],
    queryFn: () => api.adminBillingWebhooks(webhookStatus),
    enabled: page === "admin-service/billing",
  });
  const support = useQuery({
    queryKey: ["admin-support-tickets", supportStatus],
    queryFn: () => api.adminSupportTickets(supportStatus),
    enabled: page === "admin-service",
  });
  const privacyRequests = useQuery({
    queryKey: ["admin-data-rights-requests"],
    queryFn: () => api.adminDataRightsRequests(),
    enabled: page === "admin-service/privacy",
  });
  const dataObjects = useQuery({
    queryKey: ["admin-data-objects"],
    queryFn: api.adminDataObjects,
    enabled: page === "admin-data",
  });
  const dataObjectRows = useQuery({
    queryKey: [
      "admin-data-object-rows",
      dataObjectKey,
      dataObjectQuery,
      dataObjectOffset,
    ],
    queryFn: () =>
      api.adminDataObjectRows(dataObjectKey, dataObjectQuery, dataObjectOffset),
    enabled: page === "admin-data",
  });
  const patchSupport = useMutation({
    mutationFn: ({
      ticket,
      patch,
    }: {
      ticket: SupportTicket;
      patch: {
        status?: SupportTicket["status"];
        priority?: SupportTicket["priority"];
        assigned_to_id?: string | null;
      };
    }) => api.patchAdminSupportTicket(ticket.id, patch),
    onSuccess: async (updated) => {
      setSelectedSupportTicket((current) =>
        current?.id === updated.id ? updated : current,
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin-overview"] }),
        queryClient.invalidateQueries({ queryKey: ["admin-support-tickets"] }),
      ]);
    },
  });
  const commentSupport = useMutation({
    mutationFn: ({ ticket, message, emailRequester }: { ticket: SupportTicket; message: string; emailRequester: boolean }) =>
      api.commentSupportTicket(ticket.id, message, emailRequester),
    onSuccess: async (updated) => {
      setSelectedSupportTicket((current) =>
        current?.id === updated.id ? updated : current,
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin-overview"] }),
        queryClient.invalidateQueries({ queryKey: ["admin-support-tickets"] }),
      ]);
    },
  });
  const patchPrivacyRequest = useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: string;
      patch: Parameters<typeof api.patchAdminDataRightsRequest>[1];
    }) => api.patchAdminDataRightsRequest(id, patch),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin-overview"] }),
        queryClient.invalidateQueries({
          queryKey: ["admin-data-rights-requests"],
        }),
        queryClient.invalidateQueries({
          queryKey: ["admin-operations-health"],
        }),
      ]);
    },
  });
  const mutateDataObject = useMutation({
    mutationFn: async ({
      operation,
      rowId,
      values,
    }: {
      operation: "create" | "update" | "delete";
      rowId?: string;
      values: Record<string, unknown>;
    }) => {
      if (operation === "create")
        return api.createAdminDataObject(dataObjectKey, values);
      if (!rowId)
        throw new Error("Select a row before updating or archiving it.");
      if (operation === "update")
        return api.patchAdminDataObject(dataObjectKey, rowId, values);
      await api.deleteAdminDataObject(dataObjectKey, rowId);
      return {};
    },
    onSuccess: async () => {
      setDataMutationError("");
      setDataMutationRowId("");
      setDataMutationValues("{}");
      setEditingData(false); dataDraft.markClean();
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin-data-objects"] }),
        queryClient.invalidateQueries({
          queryKey: ["admin-data-object-rows", dataObjectKey],
        }),
      ]);
    },
  });
  const runDataMutation = (operation: "create" | "update" | "delete") => {
    try {
      const parsed = JSON.parse(dataMutationValues);
      if (!parsed || Array.isArray(parsed) || typeof parsed !== "object")
        throw new Error("Mutation values must be a JSON object.");
      setDataMutationError("");
      mutateDataObject.mutate({
        operation,
        rowId: dataMutationRowId || undefined,
        values: parsed as Record<string, unknown>,
      });
    } catch (caught) {
      setDataMutationError((caught as Error).message);
    }
  };
  const selectDataObject = (key: string) => {
    if (!confirmAdminLeave()) return;
    setDataObjectKey(key);
    setDataObjectOffset(0);
    setDataMutationRowId("");
    setDataMutationValues("{}");
    setDataMutationError("");
    setEditingData(false); dataDraft.markClean();
  };
  const openPendingProposals = () => {
    selectDataObject("change-proposals");
    setDataObjectQuery("pending");
    navigate("admin-data");
  };
  const openSupportQueue = () => {
    setSupportStatus("active");
    navigate("admin-service");
  };
  useEffect(() => { setEditingData(false); setRecord(null); dataDraft.markClean(); setSelectedSupportTicket(null); }, [page]);
  const counts = overview.data?.counts;
  const metrics = [
    { label: "Users", value: counts?.users },
    { label: "Organisations", value: counts?.organizations },
    { label: "Billing failures", value: counts?.failed_billing_events, action: () => { setWebhookStatus("failed"); navigate("admin-service/billing"); } },
    { label: "Projects", value: counts?.projects },
    { label: "Boards", value: counts?.boards },
    {
      label: "Pending proposals",
      value: counts?.pending_proposals,
      action: openPendingProposals,
    },
    {
      label: "Open support",
      value: counts?.open_support_tickets,
      action: openSupportQueue,
    },
    { label: "Privacy requests", value: counts?.open_data_rights_requests, action: () => navigate("admin-service/privacy") },
  ];
  const attentionMetrics = new Set([
    "Billing failures",
    "Pending proposals",
    "Open support",
    "Privacy requests",
  ]);
  return (
    <AdminShell brand="Costruct" groups={adminGroups} page={page} navigate={navigate} onBack={onBack}>
      {page === 'admin-overview' && <><AdminQueryState query={overview} label="Platform overview" />
      <section
        id="admin-overview-content"
        className="admin-metrics"
        aria-label="Platform totals"
      >
        {metrics.filter(item => !attentionMetrics.has(item.label)).map(({ label, value, action }) => {
          const className = [
            attentionMetrics.has(label) && Number(value) > 0
              ? "admin-metric--attention"
              : "",
            action ? "admin-metric--link" : "",
          ]
            .filter(Boolean)
            .join(" ");
          const content = (
            <>
              <span>{label}</span>
              {label === "Users" && <small>{counts?.active_users ?? "—"} active users</small>}
              <strong>{value ?? "—"}</strong>
              {action && (
                <small>
                  View queue <b aria-hidden="true">→</b>
                </small>
              )}
            </>
          );
          return action ? (
            <button
              type="button"
              className={className}
              aria-label={`${label}: ${value ?? "loading"}. View queue`}
              key={label}
              onClick={action}
            >
              {content}
            </button>
          ) : (
            <article className={className || undefined} key={label}>
              {content}
            </article>
          );
        })}
      </section>
      <section className="admin-attention"><h2>Needs attention</h2><div>{metrics.filter(item => attentionMetrics.has(item.label)).map(({ label, value, action }) => <button key={label} onClick={action} aria-label={`${label}: ${value ?? 'loading'}. View queue`}><span>{label}</span><strong>{value ?? '—'}</strong><span aria-hidden="true">→</span></button>)}</div></section>
      <section className="admin-events"><header><h2>Recent activity</h2><button onClick={() => navigate('admin-operations/events')}>View audit events</button></header><ol>{overview.data?.recent_events.slice(0, 5).map(event => <li key={event.id}><span><strong>{event.event_type.replaceAll('.', ' · ')}</strong><small>{new Date(event.created_at).toLocaleString()}</small></span></li>)}</ol>{overview.data && !overview.data.recent_events.length && <p>No platform events yet.</p>}</section></>}
      {page.startsWith('admin-ai/') && <AdminAIControlPlane key={page} page={page.split('/')[1] as 'providers' | 'models' | 'policy' | 'specialists' | 'usage'} onNavigate={navigate} />}

      {page === "admin-data" && <>
      <section
        id="admin-data-content"
        className="admin-data-browser"
        aria-label="Platform data objects"
      >
        <header>
          <div>
            <span>Canonical data</span>
            <h2>Data object administration</h2>
            <p>
              Inspect allowlisted platform records without exposing secret
              fields.
            </p>
          </div>
          <div className="admin-data-browser__filters">
            <label>
              Data object
              <select
                aria-label="Data object type"
                value={dataObjectKey}
                disabled={dataObjects.isLoading}
                onChange={(event) => selectDataObject(event.target.value)}
              >
                {dataObjects.data?.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label} ({item.count})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Search rows
              <input
                type="search"
                value={dataObjectQuery}
                onChange={(event) => {
                  setDataObjectQuery(event.target.value);
                  setDataObjectOffset(0);
                }}
                placeholder="Search selected object"
              />
            </label>
          </div>
        </header>
        {dataObjectRows.data?.mutations && !editingData && <button onClick={() => { setDataMutationRowId(''); setDataMutationValues('{}'); setEditingData(true); }}>Create record</button>}
        {editingData && dataObjectRows.data?.mutations && (
          <section
            className="admin-data-mutation"
            {...dataDraft.draftProps}
            aria-label={`${dataObjectRows.data.label} mutations`}
          >
            <header>
              <strong>{dataMutationRowId ? "Edit record" : "Create record"}</strong><button onClick={() => { if (!dataDraft.dirty || window.confirm("Discard unsaved record changes?")) { setEditingData(false); dataDraft.markClean(); } }}>Cancel</button>
              <small>
                {dataMutationRowId
                  ? `Selected ${dataMutationRowId}`
                  : `Create fields: ${dataObjectRows.data.mutations.create_fields.join(", ")}`}
              </small>
            </header>
            <textarea
              aria-label="Administrative mutation JSON"
              value={dataMutationValues}
              onChange={(event) => setDataMutationValues(event.target.value)}
              rows={4}
              spellCheck={false}
            />
            <div>
              <button
                type="button"
                disabled={mutateDataObject.isPending}
                onClick={() => runDataMutation("create")}
              >
                Create
              </button>
              <button
                type="button"
                disabled={!dataMutationRowId || mutateDataObject.isPending}
                onClick={() => runDataMutation("update")}
              >
                Update selected
              </button>
              <button
                type="button"
                disabled={!dataMutationRowId || mutateDataObject.isPending}
                onClick={() => runDataMutation("delete")}
              >
                Archive selected
              </button>
            </div>
            {(dataMutationError || mutateDataObject.isError) && (
              <p role="alert">
                {dataMutationError || (mutateDataObject.error as Error).message}
              </p>
            )}
          </section>
        )}
        {dataObjectRows.isLoading && <p>Loading data objects…</p>}
        {dataObjectRows.isError && (
          <p role="alert">This data object could not be loaded. <button onClick={() => void dataObjectRows.refetch()}>Try again</button></p>
        )}
        {dataObjectRows.data && (
          <>
            <div className="admin-data-browser__table">
              <table>
                <thead>
                  <tr>
                    {dataObjectRows.data.columns.map((column) => (
                      <th key={column}>{column.replaceAll("_", " ")}</th>
                    ))}
                    <th>Details</th>{dataObjectRows.data.mutations && <th>Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {dataObjectRows.data.rows.map((row, index) => (
                    <tr key={String(row.id || index)}>
                      {dataObjectRows.data.columns.map((column) => {
                        const value = row[column];
                        const rendered =
                          value == null
                            ? "—"
                            : typeof value === "object"
                              ? JSON.stringify(value)
                              : String(value);
                        return (
                          <td key={column} title={rendered}>
                            {rendered}
                          </td>
                        );
                      })}
                      <td><button onClick={() => setRecord(row)}>View record</button></td>
                      {dataObjectRows.data!.mutations && (
                        <td>
                          <button
                            type="button"
                            onClick={() => {
                              if (!confirmAdminLeave()) return;
                              setEditingData(true);
                              setDataMutationRowId(String(row.id));
                              setDataMutationValues(
                                JSON.stringify(
                                  Object.fromEntries(
                                    dataObjectRows
                                      .data!.mutations!.update_fields.filter(
                                        (field) => field in row,
                                      )
                                      .map((field) => [field, row[field]]),
                                  ),
                                  null,
                                  2,
                                ),
                              );
                            }}
                          >
                            Edit
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <footer>
              <span>
                {dataObjectRows.data.total
                  ? `${dataObjectRows.data.offset + 1}–${Math.min(dataObjectRows.data.offset + dataObjectRows.data.limit, dataObjectRows.data.total)} of ${dataObjectRows.data.total}`
                  : "No rows"}
              </span>
              <div>
                <button
                  disabled={dataObjectRows.data.offset === 0}
                  onClick={() =>
                    setDataObjectOffset(
                      Math.max(
                        0,
                        dataObjectOffset - dataObjectRows.data!.limit,
                      ),
                    )
                  }
                >
                  Previous
                </button>
                <button
                  disabled={
                    dataObjectRows.data.offset + dataObjectRows.data.limit >=
                    dataObjectRows.data.total
                  }
                  onClick={() =>
                    setDataObjectOffset(
                      dataObjectOffset + dataObjectRows.data!.limit,
                    )
                  }
                >
                  Next
                </button>
              </div>
            </footer>
          </>
        )}
      </section>
      </>}
      {page === "admin-operations" && <>
      <section
        id="admin-operations-content"
        className="admin-operations"
        aria-label="Component health"
      >
        <header>
          <div>
            <span>Operations</span>
            <h2>Component health</h2>
          </div>
          <small>
            {operations.data
              ? `${operations.data.environment} · schema ${operations.data.database.schema_revision}`
              : "Checking components…"}
          </small>
        </header>
        {operations.isError && (
          <p role="alert">Component health could not be loaded. <button onClick={() => void operations.refetch()}>Try again</button></p>
        )}
        {operations.data && (
          <div>
            <article>
              <small>Database</small>
              <strong>{operations.data.database.status}</strong>
              <span>{operations.data.database.latency_ms} ms</span>
            </article>
            {Object.entries(operations.data.components).map(([name, value]) => (
              <article key={name}>
                <small>{name.replaceAll("_", " ")}</small>
                <strong>{value.replaceAll("_", " ")}</strong>
              </article>
            ))}
            <article>
              <small>Agent queue</small>
              <strong>
                {operations.data.queues.agent_queued} queued ·{" "}
                {operations.data.queues.agent_active} active
              </strong>
            </article>
            <article>
              <small>Worker capacity</small>
              <strong>
                {operations.data.workers.active_jobs} /{" "}
                {operations.data.workers.capacity} active
              </strong>
              <span>
                {operations.data.workers.online} online ·{" "}
                {operations.data.workers.stale} stale
              </span>
            </article>
            <article>
              <small>MCP requests</small>
              <strong>{operations.data.queues.mcp_active} active</strong>
            </article>
          </div>
        )}
      </section>
      <AdminAIControlPlane page="runtime" />
      </>}
      {page === "admin-operations/analytics" && <>
      <AdminSiteTraffic />
      <section
        className="admin-operations"
        aria-label="Consented product analytics"
      >
        <header>
          <div>
            <span>Only visitors who allowed analytics · button clicks, not page views</span>
            <h2>Consented product analytics</h2>
          </div>
          <small>
            {analytics.data
              ? `${analytics.data.total} events · last ${analytics.data.days} days`
              : "Loading aggregate events…"}
          </small>
        </header>
        {analytics.isError && (
          <p role="alert">Product analytics could not be loaded. <button onClick={() => void analytics.refetch()}>Try again</button></p>
        )}
        {analytics.data && (
          <div>
            {analytics.data.events.map((event) => (
              <article key={`${event.event_name}-${event.surface}`}>
                <small>{event.surface.replaceAll("_", " ")}</small>
                <strong>{event.event_name.replaceAll("_", " ")}</strong>
                <span>{event.count}</span>
              </article>
            ))}
            {!analytics.data.events.length && (
              <p>No consented analytics events in this window.</p>
            )}
          </div>
        )}
      </section>
      </>}
      {page.startsWith("admin-access") && <AdminAccounts key={page} currentUserId={currentUserId} page={page === "admin-access/users" ? "users" : "organizations"} onNavigate={navigate} />}
      {page === "admin-operations/events" && <><AdminQueryState query={overview} label="Audit events" />
      <section className="admin-grid admin-grid--events">
        <article className="admin-events">
          <header><span>Governance</span><h2>Recent platform events</h2></header>
          {overview.data && !overview.data.recent_events.length && <p>No platform administration events yet.</p>}
          <ol>{overview.data?.recent_events.map((event) => <li key={event.id}><i>◆</i><span><strong>{event.event_type.replaceAll(".", " · ")}</strong><small>{new Date(event.created_at).toLocaleString()}</small></span></li>)}</ol>
        </article>
      </section>
      </>}
      {page === "admin-service" && <>
      <section id="admin-service-content" className="admin-support">
        <header>
          <div>
            <span>Human support</span>
            <h2>Support routing and status</h2>
          </div>
          <label>
            Status
            <select
              aria-label="Support ticket status"
              value={supportStatus}
              onChange={(event) => setSupportStatus(event.target.value)}
            >
              <option value="">All</option>
              <option value="active">Open queue</option>
              <option value="open">Open</option>
              <option value="in_progress">In progress</option>
              <option value="waiting_on_requester">Waiting on requester</option>
              <option value="resolved">Resolved</option>
              <option value="closed">Closed</option>
            </select>
          </label>
        </header>
        {support.isLoading && <p>Loading support tickets…</p>}
        {support.isError && (
          <p role="alert">Support tickets could not be loaded. <button onClick={() => void support.refetch()}>Try again</button></p>
        )}
        <div>
          {support.data?.map((ticket) => (
            <article key={ticket.id}>
              <button
                type="button"
                className="admin-support__ticket-link"
                aria-label={`Open ticket: ${ticket.subject}`}
                onClick={() => setSelectedSupportTicket(ticket)}
              >
                <strong>{ticket.subject}</strong>
                <small>
                  {ticket.requester_email} ·{" "}
                  {new Date(ticket.updated_at).toLocaleString()}
                </small>
                <em>
                  View history <b aria-hidden="true">→</b>
                </em>
              </button>
              <label>
                Priority
                <select
                  aria-label={`Priority for ${ticket.subject}`}
                  value={ticket.priority}
                  disabled={patchSupport.isPending}
                  onChange={(event) =>
                    patchSupport.mutate({
                      ticket,
                      patch: {
                        priority: event.target
                          .value as SupportTicket["priority"],
                      },
                    })
                  }
                >
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                  <option value="urgent">Urgent</option>
                </select>
              </label>
              <label>
                Status
                <select
                  aria-label={`Status for ${ticket.subject}`}
                  value={ticket.status}
                  disabled={patchSupport.isPending}
                  onChange={(event) =>
                    patchSupport.mutate({
                      ticket,
                      patch: {
                        status: event.target.value as SupportTicket["status"],
                      },
                    })
                  }
                >
                  <option value="open">Open</option>
                  <option value="in_progress">In progress</option>
                  <option value="waiting_on_requester">
                    Waiting on requester
                  </option>
                  <option value="resolved">Resolved</option>
                  <option value="closed">Closed</option>
                </select>
              </label>
              <div className="admin-support__actions">
                <button
                  type="button"
                  disabled={patchSupport.isPending}
                  onClick={() => {
                    if (ticket.assigned_to_id === currentUserId) {
                      setSelectedSupportTicket(ticket);
                      return;
                    }
                    patchSupport.mutate({
                      ticket,
                      patch: { assigned_to_id: currentUserId },
                    });
                  }}
                >
                  {ticket.assigned_to_id === currentUserId
                    ? "Change owner"
                    : "Assign to me"}
                </button>
                <button
                  type="button"
                  className="admin-support__view"
                  aria-label={`View ticket: ${ticket.subject}`}
                  onClick={() => setSelectedSupportTicket(ticket)}
                >
                  View ticket
                </button>
              </div>
            </article>
          ))}
        </div>
        {!support.isLoading && !support.data?.length && (
          <p>No support tickets in this view.</p>
        )}
        {patchSupport.isError && (
          <p role="alert">The support ticket could not be updated.</p>
        )}
      </section>
      </>}
      {page === "admin-service/privacy" && <>
      <section className="admin-support">
        <header>
          <div>
            <span>Privacy operations</span>
            <h2>Data-rights requests</h2>
          </div>
          <small>
            {privacyRequests.data?.length ?? 0} in the current queue
          </small>
        </header>
        <label className="admin-privacy-filter">Filter by status<select value={privacyStatus} onChange={event => setPrivacyStatus(event.target.value)}><option value="">All statuses</option>{['submitted', 'in_review', 'waiting_on_requester', 'fulfilled', 'rejected', 'cancelled'].map(status => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}</select></label>
        {privacyRequests.isLoading && <p role="status">Loading privacy requests…</p>}
        {privacyRequests.isError && (
          <p role="alert">Data-rights requests could not be loaded. <button onClick={() => void privacyRequests.refetch()}>Try again</button></p>
        )}
        <div>
          {privacyRequests.data?.filter(item => !privacyStatus || item.status === privacyStatus).map((item) => (
            <article key={item.id}>
              <span>
                <strong>{item.request_type.replaceAll("_", " ")}</strong>
                <small>
                  {item.requester_email} · due{" "}
                  {new Date(item.due_at).toLocaleDateString()}
                </small>
              </span>
              <label>
                Status
                <select
                  aria-label={`Privacy status for ${item.requester_email}`}
                  value={item.status}
                  disabled={patchPrivacyRequest.isPending}
                  onChange={(event) => {
                    const status = event.target.value as typeof item.status;
                    const resolution_summary = [
                      "fulfilled",
                      "rejected",
                    ].includes(status)
                      ? window.prompt("Resolution summary") || ""
                      : undefined;
                    patchPrivacyRequest.mutate({
                      id: item.id,
                      patch: {
                        status,
                        ...(resolution_summary !== undefined
                          ? { resolution_summary }
                          : {}),
                      },
                    });
                  }}
                >
                  <option value="submitted">Submitted</option>
                  <option value="in_review">In review</option>
                  <option value="waiting_on_requester">
                    Waiting on requester
                  </option>
                  <option value="fulfilled">Fulfilled</option>
                  <option value="rejected">Rejected</option>
                  <option value="cancelled">Cancelled</option>
                </select>
              </label>
              <button
                type="button"
                disabled={
                  patchPrivacyRequest.isPending ||
                  item.assigned_to_id === currentUserId
                }
                onClick={() =>
                  patchPrivacyRequest.mutate({
                    id: item.id,
                    patch: {
                      assigned_to_id: currentUserId,
                      status: "in_review",
                    },
                  })
                }
              >
                {item.assigned_to_id === currentUserId
                  ? "Assigned to you"
                  : "Assign to me"}
              </button>
            </article>
          ))}
        </div>
        {!privacyRequests.isLoading && !privacyRequests.isError && !privacyRequests.data?.filter(item => !privacyStatus || item.status === privacyStatus).length && (
          <p>No data-rights requests match this view.</p>
        )}
        {patchPrivacyRequest.isError && (
          <p role="alert">The data-rights request could not be updated.</p>
        )}
      </section>
      </>}
      {page === "admin-service/billing" && <>
      <section className="admin-billing-events">
        <header>
          <div>
            <span>Stripe operations</span>
            <h2>Billing webhook diagnostics</h2>
          </div>
          <label>
            Status
            <select
              aria-label="Billing webhook status"
              value={webhookStatus}
              onChange={(event) => setWebhookStatus(event.target.value)}
            >
              <option value="">All</option>
              <option value="failed">Failed</option>
              <option value="processing">Processing</option>
              <option value="rejected">Rejected</option>
              <option value="succeeded">Succeeded</option>
              <option value="ignored">Ignored</option>
            </select>
          </label>
        </header>
        {webhooks.isLoading && <p>Loading billing events…</p>}
        {webhooks.isError && (
          <p role="alert">Billing diagnostics could not be loaded. <button onClick={() => void webhooks.refetch()}>Try again</button></p>
        )}
        {!webhooks.isLoading && !webhooks.isError && !webhooks.data?.length && (
          <p>No billing webhook events yet.</p>
        )}
        <ol>
          {webhooks.data?.map((event) => (
            <li key={event.id}>
              <i
                className={`billing-event-status billing-event-status--${event.status}`}
              >
                {event.status}
              </i>
              <span>
                <strong>{event.event_type}</strong>
                <small>
                  {event.provider_event_id} · {event.livemode ? "Live" : "Test"}{" "}
                  · {new Date(event.event_created_at).toLocaleString()}
                </small>
                {event.last_error && <em>{event.last_error}</em>}
              </span>
              <b>
                {event.attempt_count} attempt
                {event.attempt_count === 1 ? "" : "s"}
              </b>
            </li>
          ))}
        </ol>
      </section>
      </>}
      {record && <AdminRecordDialog record={record} onClose={() => setRecord(null)} />}
      {selectedSupportTicket && (
        <AdminSupportTicketDialog
          ticket={selectedSupportTicket}
          currentUserId={currentUserId}
          assignees={supportAssignees.data ?? []}
          assigneesLoading={supportAssignees.isLoading}
          assigneesError={supportAssignees.isError}
          busy={patchSupport.isPending || commentSupport.isPending}
          error={
            patchSupport.isError
              ? "The workflow update could not be saved. Please try again."
              : commentSupport.isError
                ? "Your reply could not be added. Your draft is still here."
                : ""
          }
          onClose={() => {
            setSelectedSupportTicket(null);
            patchSupport.reset();
            commentSupport.reset();
          }}
          onPatch={(patch) =>
            patchSupport.mutate({ ticket: selectedSupportTicket, patch })
          }
          onComment={(message, emailRequester) =>
            commentSupport.mutateAsync({
              ticket: selectedSupportTicket,
              message,
              emailRequester,
            })
          }
        />
      )}
    </AdminShell>
  );
}

export function AdminConsole(props: { currentUserId: string; onBack: () => void }) {
  return <AdminViewStateProvider><AdminWorkspace {...props} /></AdminViewStateProvider>;
}
