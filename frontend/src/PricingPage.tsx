import { useEffect, useMemo, useState, type MouseEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  api,
  type BillingCycle,
  type CreditPack,
  type DeploymentType,
  type Organization,
  type PaidPlanKey,
  type PublicPlan,
} from "./api";
import { BillingDialog } from "./BillingDialog";
import { SOURCE_REPOSITORY_PUBLIC, SOURCE_REPOSITORY_URL, SourceCodeLink, SourceCodeText } from "./SourceCodeLink";
import { boardPath, boardRouteFromPath } from "./routing";
import { publicPageForPath } from "./publicPages";
import { SupportDialog } from "./SupportDialog";
import "./PricingPage.css";

// Shared with the build-time prerender, which seeds these from the live
// catalogue so the static page shows real plans.
export const PUBLIC_PLANS_QUERY_KEY = ["public-plans"] as const;
export const PUBLIC_CREDIT_PACKS_QUERY_KEY = ["public-credit-packs"] as const;

// The page also renders in Node at build time, where there is no window.
const currentLocation = () =>
  typeof window === "undefined" ? { search: "", hash: "" } : window.location;

export interface PricingPageUser {
  id: string;
  email: string;
  display_name: string;
  is_platform_admin: boolean;
  email_verified: boolean;
}

export interface PricingPageProps {
  user: PricingPageUser | null;
  onNavigate: (path: string) => void;
  onSignIn: () => void;
  onRegister: () => void;
  onDashboard: () => void;
}

const planOrder: Record<PublicPlan["key"], number> = {
  free: 0,
  pro: 1,
  team: 2,
  enterprise: 3,
};
const planNumber = new Intl.NumberFormat("en-US");
const additionalEditorSeatsFeature = "Additional editor seats available";
const simpleCancellationFeature =
  "Cancel at any time; keep full access until the end of your billing period";
const selfHostedCancellationFeature =
  "Cancel at any time; keep running every release your licence covered";
const deploymentLabels: Record<DeploymentType, string> = {
  hosted: "Costruct-hosted",
  self_hosted: "Self-hosted",
};

/** Plans from an older API carry no deployment prices; never show them as current. */
export function isCurrentCatalogue(plans: PublicPlan[] | undefined) {
  return Boolean(plans?.length && plans.every((plan) => plan.deployments));
}

function Wordmark() {
  return (
    <span className="pricing-wordmark">
      co<i>:</i>struct
    </span>
  );
}

function formatPrice(
  plan: PublicPlan,
  deployment: DeploymentType,
  cycle: BillingCycle,
) {
  const option = plan.deployments[deployment];
  if (option.kind === "contact") {
    return {
      value: "Let’s talk",
      qualifier: "Same per-editor pricing, plus extras agreed with you",
    };
  }
  if (option.kind === "trial") {
    return { value: "Free trial", qualifier: "Evaluation only · not for production" };
  }
  if (option.kind === "free") {
    return plan.production_use
      ? {
          value: "Free",
          qualifier: `Production use for up to ${option.free_up_to_editors ?? 3} editors`,
        }
      : { value: "Free", qualifier: "Development, testing and evaluation" };
  }
  const price = option[cycle];
  const unit = price?.pricing_unit === "editor" ? "per editor" : "per workspace";
  const from =
    price && price.minimum_seats > 1
      ? ` · from ${price.minimum_seats} editors`
      : "";
  return {
    value: `$${planNumber.format(price?.amount_usd ?? 0)}`,
    qualifier: `${unit} / ${cycle === "yearly" ? "year" : "month"}${from}`,
  };
}

function editorAllowance(plan: PublicPlan) {
  if (plan.key === "enterprise") return "By agreement";
  if (plan.editor_allowance === null) return "Unlimited";
  return plan.editor_allowance === 1
    ? "1"
    : `Up to ${planNumber.format(plan.editor_allowance)}`;
}

function formatLimit(value: number | null) {
  return value === null ? "Unlimited" : planNumber.format(value);
}

function PricingSkeleton() {
  return (
    <section
      className="pricing-catalogue"
      aria-label="Pricing catalogue"
      aria-busy="true"
    >
      <p className="pricing-loading-copy" role="status">
        Loading current plans…
      </p>
      <div className="pricing-plan-grid pricing-plan-grid--loading">
        {[0, 1, 2, 3].map((card) => (
          <article
            className="pricing-plan-skeleton"
            key={card}
            aria-hidden="true"
          >
            <span />
            <strong />
            <i />
            <i />
            <i />
            <b />
          </article>
        ))}
      </div>
    </section>
  );
}

function PlanCard({
  plan,
  deployment,
  cycle,
  user,
  organization,
  organizationsPending,
  onRegister,
  onDashboard,
  onBilling,
  onSupport,
}: {
  plan: PublicPlan;
  deployment: DeploymentType;
  cycle: BillingCycle;
  user: PricingPageUser | null;
  organization?: Organization;
  organizationsPending: boolean;
  onRegister: () => void;
  onDashboard: () => void;
  onBilling: (
    organization: Organization,
    plan: PaidPlanKey,
    deployment: DeploymentType,
    cycle: BillingCycle,
  ) => void;
  onSupport: () => void;
}) {
  const price = formatPrice(plan, deployment, cycle);
  const option = plan.deployments[deployment];
  const selfHosted = deployment === "self_hosted";
  const isCurrent = !selfHosted && organization?.plan_key === plan.key;
  let cta = `Choose ${plan.name}`;
  let disabled = false;
  let action: () => void = onRegister;
  let href: string | undefined;
  let note: string | null = null;

  if (plan.key === "free" || option.kind === "free") {
    if (selfHosted && SOURCE_REPOSITORY_PUBLIC) {
      cta = "Get the source";
      href = SOURCE_REPOSITORY_URL;
    } else if (selfHosted) {
      cta = "Source code coming soon";
      disabled = true;
    } else if (user) {
      cta = isCurrent ? "Current plan" : "Open your dashboard";
      disabled = Boolean(isCurrent);
      action = onDashboard;
    } else {
      cta = "Start a free trial";
    }
  } else if (plan.key === "enterprise") {
    cta = user ? "Talk to us" : "Create an account to enquire";
    action = user ? onSupport : onRegister;
  } else if (selfHosted && !option.checkout_available) {
    // Never take payment before a production licence can be delivered.
    cta = user ? "Ask for a licence" : "Create an account to enquire";
    action = user ? onSupport : onRegister;
    note = "Online checkout for self-hosted licences is not open yet. Teams of up to 3 editors need no licence.";
  } else {
    const paidPlan = plan.key as PaidPlanKey;
    if (!user) {
      action = onRegister;
    } else if (organizationsPending || !organization) {
      cta = organizationsPending
        ? "Loading billing access…"
        : "Billing admin required";
      disabled = true;
    } else {
      cta = isCurrent ? "Manage billing" : `Choose ${plan.name}`;
      action = () => onBilling(organization, paidPlan, deployment, cycle);
      disabled = !option[cycle]?.checkout_available && !isCurrent;
      if (disabled) cta = "Checkout unavailable";
    }
  }

  const label = {
    free: "Try before you depend on it",
    pro: "One editor",
    team: "From one editor",
    enterprise: "Tailored operations",
  }[plan.key];
  const features = [
    ...plan.features.filter(
      (feature) =>
        plan.extra_seat_checkout_available ||
        feature !== additionalEditorSeatsFeature,
    ),
    ...(selfHosted && plan.key === "team"
      ? [`Free for up to ${option.free_up_to_editors ?? 3} editors; from ${option.monthly?.minimum_seats ?? 4}, every editor is licensed`]
      : []),
    ...(plan.self_service && option.kind === "subscription"
      ? [selfHosted ? selfHostedCancellationFeature : simpleCancellationFeature]
      : []),
  ];
  return (
    <article
      className={`pricing-plan pricing-plan--${plan.key}${plan.key === "team" ? " pricing-plan--featured" : ""}`}
    >
      <header>
        <div>
          <span>{label}</span>
          <h2>{plan.name}</h2>
        </div>
        {isCurrent && <small className="pricing-current-badge">Current</small>}
      </header>
      <p className="pricing-plan-description">{plan.description}</p>
      <p className="pricing-plan-price">
        <strong>{price.value}</strong>
        <span>{price.qualifier}</span>
      </p>
      {href ? (
        <a
          className="pricing-plan-cta"
          href={href}
          target="_blank"
          rel="noreferrer"
        >
          {cta}
          <span aria-hidden="true">→</span>
        </a>
      ) : (
        <button
          className="pricing-plan-cta"
          type="button"
          disabled={disabled}
          onClick={action}
        >
          {cta}
          <span aria-hidden="true">→</span>
        </button>
      )}
      {note && <p className="pricing-plan-note">{note}</p>}
      <dl className="pricing-limits" aria-label={`${plan.name} limits`}>
        <div>
          <dt>Editors</dt>
          <dd>{editorAllowance(plan)}</dd>
        </div>
        <div>
          <dt>Viewers</dt>
          <dd>
            {plan.max_viewers_per_project === null
              ? "Unlimited"
              : `${planNumber.format(plan.max_viewers_per_project)} per project`}
          </dd>
        </div>
        <div>
          <dt>Projects</dt>
          <dd>{formatLimit(plan.max_projects)}</dd>
        </div>
        <div>
          <dt>Version snapshots</dt>
          <dd>
            {plan.max_historical_model_count === null
              ? "Unlimited"
              : `Last ${planNumber.format(plan.max_historical_model_count)}`}
          </dd>
        </div>
        {plan.extra_seat_checkout_available &&
          plan.per_seat_price_monthly_usd !== null && (
            <div>
              <dt>Additional editor</dt>
              <dd>${plan.per_seat_price_monthly_usd}/month</dd>
            </div>
          )}
        <div>
          <dt>AI usage</dt>
          <dd>Separate &amp; optional</dd>
        </div>
      </dl>
      <div className="pricing-features">
        <h3>What’s included</h3>
        <ul>
          {features.map((feature) => (
            <li key={feature}>
              <span aria-hidden="true">✓</span>
              {feature}
            </li>
          ))}
        </ul>
      </div>
    </article>
  );
}

function FairPricing() {
  const points = [
    ["Pay for editors, never viewers", "Costruct-hosted costs $6 a month per editor. Self-hosted is free for up to 3 editors; from 4, every editor is $5 a month."],
    ["Viewers are unlimited", "Share models with everyone who needs to read them, at no charge."],
    ["Nothing metered", "No charges for projects, diagrams, models, processes, or MCP requests."],
    ["AI is separate and optional", "Use prepaid AI credit at the published model rates, or bring your own provider key."],
    ["Same product, your choice of operation", "Self-hosted and Costruct-hosted get the same core capabilities. Hosting pays for upgrades, monitoring, and backups, not for features."],
    ["No ceiling on team size", "Team has no editor cap, and its price stays published at any size. Add or remove seats yourself in Billing."],
    ["Enterprise means extras, not a toll", "Talk to us when you want support, an SLA, a security review, invoicing, or contract terms. The per-editor price stays the same."],
  ] as const;
  return (
    <section
      className="pricing-fair"
      aria-labelledby="pricing-fair-title"
    >
      <header>
        <p className="pricing-eyebrow">Fair by design</p>
        <h2 id="pricing-fair-title">What every plan includes.</h2>
      </header>
      <ul>
        {points.map(([title, body]) => (
          <li key={title}>
            <strong>{title}</strong>
            <span>{body}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Licensing() {
  return (
    <section
      id="licence"
      className="pricing-licence"
      aria-labelledby="pricing-licence-title"
    >
      <div>
        <p className="pricing-eyebrow">Licensing</p>
        <h2 id="pricing-licence-title">
          Source-available, with a guaranteed open-source future.
        </h2>
        <p>
          The Costruct source code is published under the Business Source
          License 1.1. You can read, run, and modify it for development,
          testing, security review, and evaluation at no charge, and run it in
          production for free in an organisation with up to three editors.
          Larger self-hosted teams need a paid licence; Costruct-hosted
          workspaces are a subscription.
        </p>
        <p>
          Each release automatically becomes available under the GNU Affero
          General Public License, version 3 or later, four years after it is
          first published.
        </p>
      </div>
      <dl>
        <div>
          <dt>Free</dt>
          <dd>
            Development, testing, security review, evaluation, and production
            use with up to 3 editors.
          </dd>
        </div>
        <div>
          <dt>Paid</dt>
          <dd>
            Self-hosted production with 4 or more editors ($5 per editor a
            month), and every Costruct-hosted workspace.
          </dd>
        </div>
        <div>
          <dt>If you cancel self-hosting</dt>
          <dd>
            Keep running, in production, every release your licence covered.
            Later versions, updates, and paid support need an active licence.
          </dd>
        </div>
        <div>
          <dt>No phone-home</dt>
          <dd>
            Self-hosted deployments never report usage to Costruct. Your
            licence file is checked offline.
          </dd>
        </div>
        <div>
          <dt>Trademarks</dt>
          <dd>
            Neither licence grants rights to the Costruct name or brand.
          </dd>
        </div>
      </dl>
      <SourceCodeText className="pricing-licence__source">Read the source on GitHub</SourceCodeText>
    </section>
  );
}

function CreditPacks({
  packs,
  organization,
  user,
  loading,
  error,
  onRegister,
  onBilling,
}: {
  packs: CreditPack[];
  organization?: Organization;
  user: PricingPageUser | null;
  loading: boolean;
  error: boolean;
  onRegister: () => void;
  onBilling: (organization: Organization, creditPackId: string) => void;
}) {
  return (
    <section
      id="credits"
      className="pricing-credits"
      aria-labelledby="pricing-credits-title"
    >
      <header>
        <div>
          <p className="pricing-eyebrow">AI billing / usage-based</p>
          <h2 id="pricing-credits-title">Buy only the AI credit you need.</h2>
        </div>
        <p>
          AI is optional and never bundled into subscriptions. Prepaid credit
          is held in US dollars and provider usage is deducted at the published
          model rate. You can also connect your own provider key instead.
        </p>
      </header>
      {loading && <p role="status">Loading AI credit packs…</p>}
      {error && <p role="alert">AI credit packs could not be loaded.</p>}
      {!loading && !error && (
        <div className="pricing-credit-grid">
          {packs.map((pack) => {
            const paidPlan = organization && organization.plan_key !== "free";
            const enabled = pack.checkout_available && Boolean(paidPlan);
            const label = !user
              ? "Create account"
              : !organization
                ? "Billing admin required"
                : !paidPlan
                  ? "Choose a paid plan first"
                  : enabled
                    ? `Buy $${pack.credit_amount_usd} credit`
                    : "Stripe price unavailable";
            return (
              <article key={pack.id}>
                <span>Prepaid AI credit</span>
                <h3>{pack.name}</h3>
                <strong>${pack.credit_amount_usd}</strong>
                <p>
                  Costs ${pack.price_usd}. The balance is shared by your
                  organisation.
                </p>
                <button
                  type="button"
                  disabled={Boolean(user) && !organization}
                  onClick={() =>
                    !user
                      ? onRegister()
                      : organization && onBilling(organization, pack.id)
                  }
                >
                  {label}
                  <i aria-hidden="true">→</i>
                </button>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function PricingPage({
  user,
  onNavigate,
  onSignIn,
  onRegister,
  onDashboard,
}: PricingPageProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const checkoutParameters = new URLSearchParams(currentLocation().search);
  const requestedReturnRoute = boardRouteFromPath(
    checkoutParameters.get("return_to") ?? "",
  );
  const checkoutReturnTo = requestedReturnRoute
    ? boardPath(requestedReturnRoute)
    : undefined;
  const [organizationId, setOrganizationId] = useState(
    () => checkoutParameters.get("organization_id") ?? "",
  );
  const [cycle, setCycle] = useState<BillingCycle>("monthly");
  const [deployment, setDeployment] = useState<DeploymentType>(() =>
    checkoutParameters.get("deployment") === "self_hosted" ? "self_hosted" : "hosted",
  );
  const [billing, setBilling] = useState<{
    organization: Organization;
    plan?: PaidPlanKey;
    deployment?: DeploymentType;
    cycle?: BillingCycle;
    creditPackId?: string;
  } | null>(null);
  const [supportOpen, setSupportOpen] = useState(false);
  const plans = useQuery({
    queryKey: PUBLIC_PLANS_QUERY_KEY,
    queryFn: api.publicPlans,
    retry: 2,
    retryDelay: 0,
    staleTime: 60_000,
  });
  const packs = useQuery({
    queryKey: PUBLIC_CREDIT_PACKS_QUERY_KEY,
    queryFn: api.publicCreditPacks,
    retry: 2,
    retryDelay: 0,
    staleTime: 60_000,
  });
  const organizations = useQuery({
    queryKey: ["organizations", "pricing"],
    queryFn: api.organizations,
    enabled: Boolean(user),
    retry: 1,
  });
  const creditSectionRequested =
    currentLocation().hash === "#credits" ||
    new URLSearchParams(currentLocation().search).get("intent") === "ai-credits";

  useEffect(() => {
    const previousTitle = document.title;
    document.title = publicPageForPath("/pricing")?.title ?? document.title;
    return () => {
      document.title = previousTitle;
    };
  }, []);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [menuOpen]);
  useEffect(() => {
    if (
      !creditSectionRequested ||
      plans.isPending ||
      packs.isPending ||
      (Boolean(user) && organizations.isPending)
    )
      return;
    const frame = window.requestAnimationFrame(() => {
      const creditSection = document.getElementById("credits");
      if (typeof creditSection?.scrollIntoView === "function") {
        creditSection.scrollIntoView({ behavior: "auto", block: "start" });
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [
    creditSectionRequested,
    organizations.isPending,
    packs.isPending,
    plans.isPending,
    user,
  ]);

  const currentCatalogue = isCurrentCatalogue(plans.data);
  const catalogue = useMemo(
    () =>
      currentCatalogue
        ? [...(plans.data ?? [])].sort(
            (left, right) => planOrder[left.key] - planOrder[right.key],
          )
        : [],
    [currentCatalogue, plans.data],
  );
  const creditPacks = useMemo(
    () =>
      [...(packs.data ?? [])].sort(
        (left, right) => left.sort_order - right.sort_order,
      ),
    [packs.data],
  );
  const manageableOrganizations = useMemo(
    () =>
      (organizations.data ?? []).filter(
        (organization) => organization.role !== "member",
      ),
    [organizations.data],
  );
  const selectedOrganization =
    manageableOrganizations.find(
      (organization) => organization.id === organizationId,
    ) ?? manageableOrganizations[0];
  const supportOrganization = selectedOrganization ?? organizations.data?.[0];
  const navigate = (path: string) => (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    setMenuOpen(false);
    onNavigate(path);
  };

  return (
    <main className="pricing-page" data-testid="pricing-page">
      <nav className="pricing-nav" aria-label="Pricing navigation">
        <a href="/" aria-label="co:struct home" onClick={navigate("/")}>
          <Wordmark />
        </a>
        <div className="pricing-nav__desktop">
          <a href="/#model" onClick={navigate("/#model")}>
            Model
          </a>
          <a href="/#readiness" onClick={navigate("/#readiness")}>
            Readiness
          </a>
          <a href="/pricing" aria-current="page" onClick={navigate("/pricing")}>
            Pricing
          </a>
          <SourceCodeLink />
          {user ? (
            <button
              className="pricing-nav__account"
              type="button"
              onClick={onDashboard}
            >
              Dashboard
            </button>
          ) : (
            <>
              <button type="button" onClick={onSignIn}>
                Log in
              </button>
              <button
                className="pricing-nav__account"
                type="button"
                onClick={onRegister}
              >
                Get started
              </button>
            </>
          )}
        </div>
        <SourceCodeLink className="pricing-nav__source-mobile" compact />
        <button
          className="pricing-nav__menu-button"
          type="button"
          aria-expanded={menuOpen}
          aria-controls="pricing-mobile-menu"
          onClick={() => setMenuOpen((open) => !open)}
        >
          Menu
        </button>
      </nav>
      {menuOpen && (
        <aside
          id="pricing-mobile-menu"
          className="pricing-mobile-menu"
          aria-label="Pricing menu"
        >
          <button
            className="pricing-mobile-menu__close"
            type="button"
            aria-label="Close menu"
            onClick={() => setMenuOpen(false)}
          >
            ×
          </button>
          <a href="/" onClick={navigate("/")}>
            Home
          </a>
          <a href="/#model" onClick={navigate("/#model")}>
            Model
          </a>
          <a href="/#readiness" onClick={navigate("/#readiness")}>
            Readiness
          </a>
          <a href="/pricing" aria-current="page" onClick={navigate("/pricing")}>
            Pricing
          </a>
          <SourceCodeText>Source code on GitHub</SourceCodeText>
          {user ? (
            <button
              type="button"
              onClick={() => {
                setMenuOpen(false);
                onDashboard();
              }}
            >
              Dashboard
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onSignIn();
                }}
              >
                Log in
              </button>
              <button
                className="primary"
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onRegister();
                }}
              >
                Get started
              </button>
            </>
          )}
        </aside>
      )}
      <header className="pricing-hero">
        <div className="pricing-hero__glow" aria-hidden="true" />
        <p className="pricing-eyebrow">Fair production pricing</p>
        <h1>
          Inspect everything.
          <br />
          Trial everything.
          <br />
          Pay only when you depend on it.
        </h1>
        <p>
          Run Costruct yourself at no charge, in production too, with up to
          three editors. Larger self-hosted teams pay $5 per editor, or let
          Costruct host it for $6 per editor with upgrades, monitoring, and
          backups included. Every release becomes AGPL open source after four
          years.
        </p>
        <div className="pricing-hero__meta">
          <span>Self-hosted: free up to 3 editors</span>
          <span>Hosted: $6 per editor</span>
          <span>Viewers always free</span>
          <span>USD, monthly or yearly</span>
        </div>
      </header>
      {user && (
        <section
          className="pricing-context"
          aria-labelledby="pricing-context-title"
        >
          <div>
            <p className="pricing-eyebrow">Billing context</p>
            <h2 id="pricing-context-title">Choose the workspace you manage.</h2>
          </div>
          {organizations.isPending && (
            <p role="status">Loading your organisations…</p>
          )}
          {organizations.isError && (
            <div className="pricing-context__error">
              <span>Organisation access could not be loaded.</span>
              <button
                type="button"
                onClick={() => void organizations.refetch()}
              >
                Retry
              </button>
            </div>
          )}
          {organizations.isSuccess && manageableOrganizations.length > 0 && (
            <label>
              Organisation
              <select
                value={selectedOrganization?.id ?? ""}
                onChange={(event) => setOrganizationId(event.target.value)}
              >
                {manageableOrganizations.map((organization) => (
                  <option value={organization.id} key={organization.id}>
                    {organization.name} · {organization.plan_name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {organizations.isSuccess && manageableOrganizations.length === 0 && (
            <p>
              You can compare every plan, but an organisation owner or
              administrator must manage billing.
            </p>
          )}
        </section>
      )}
      {(plans.isPending || (plans.isSuccess && !currentCatalogue && plans.isFetching)) && <PricingSkeleton />}
      {(plans.isError || (plans.isSuccess && !currentCatalogue && !plans.isFetching)) && (
        <section className="pricing-error" role="alert">
          <span aria-hidden="true">!</span>
          <div>
            <p className="pricing-eyebrow">Catalogue unavailable</p>
            <h2>Pricing could not be loaded.</h2>
            <p>
              We could not reach the public plan catalogue. Nothing has been
              selected or charged.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void plans.refetch()}
            disabled={plans.isFetching}
          >
            {plans.isFetching ? "Retrying…" : "Retry"}
          </button>
        </section>
      )}
      {plans.isSuccess && currentCatalogue && (
        <section
          className="pricing-catalogue"
          aria-labelledby="pricing-catalogue-title"
        >
          <header>
            <div>
              <p className="pricing-eyebrow">Subscriptions</p>
              <h2 id="pricing-catalogue-title">Choose how you run it.</h2>
              <p className="pricing-catalogue__lede">
                {deployment === "hosted"
                  ? "We operate it for you, with upgrades, monitoring, and backups included. Pay $6 a month for each editor; viewers are free."
                  : "Run it on your own infrastructure. Free for up to 3 editors; with 4 or more, every editor is $5 a month. Same core product."}
              </p>
            </div>
            <div className="pricing-switches">
            <div
              className="pricing-cycle pricing-deployment"
              role="group"
              aria-label="Deployment"
            >
              {(["hosted", "self_hosted"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={deployment === value}
                  onClick={() => setDeployment(value)}
                >
                  {deploymentLabels[value]}
                </button>
              ))}
            </div>
            <div
              className="pricing-cycle"
              role="group"
              aria-label="Billing cycle"
            >
              <button
                type="button"
                aria-pressed={cycle === "monthly"}
                onClick={() => setCycle("monthly")}
              >
                Monthly
              </button>
              <button
                type="button"
                aria-pressed={cycle === "yearly"}
                onClick={() => setCycle("yearly")}
              >
                Yearly <span>2 months free</span>
              </button>
            </div>
            </div>
          </header>
          <div className="pricing-plan-grid">
            {catalogue.map((plan) => (
              <PlanCard
                key={plan.key}
                plan={plan}
                deployment={deployment}
                cycle={cycle}
                user={user}
                organization={selectedOrganization}
                organizationsPending={organizations.isPending}
                onRegister={onRegister}
                onDashboard={onDashboard}
                onBilling={(organization, selectedPlan, selectedDeployment, selectedCycle) =>
                  setBilling({
                    organization,
                    plan: selectedPlan,
                    deployment: selectedDeployment,
                    cycle: selectedCycle,
                  })
                }
                onSupport={() => setSupportOpen(true)}
              />
            ))}
          </div>
        </section>
      )}
      <FairPricing />
      <CreditPacks
        packs={creditPacks}
        organization={selectedOrganization}
        user={user}
        loading={packs.isPending}
        error={packs.isError}
        onRegister={onRegister}
        onBilling={(organization, creditPackId) => setBilling({ organization, creditPackId })}
      />
      <Licensing />
      <section className="pricing-trust" aria-labelledby="pricing-trust-title">
        <div aria-hidden="true">⌁</div>
        <article>
          <p className="pricing-eyebrow">Ownership &amp; privacy</p>
          <h2 id="pricing-trust-title">Your models remain yours.</h2>
          <p>
            Workspace access follows your organisation and project permissions.
            Billing details stay on Stripe’s hosted pages, outside co:struct.
          </p>
        </article>
        <nav aria-label="Legal information">
          <button type="button" onClick={() => onNavigate("/legal/privacy")}>
            Privacy
          </button>
          <button type="button" onClick={() => onNavigate("/legal/terms")}>
            Terms
          </button>
        </nav>
      </section>
      <section className="pricing-closing">
        <p className="pricing-eyebrow">Ready when you are</p>
        <h2>
          Govern the work
          <br />
          before it moves.
        </h2>
        {user ? (
          <button type="button" onClick={onDashboard}>
            Return to your dashboard <span aria-hidden="true">→</span>
          </button>
        ) : (
          <button type="button" onClick={onRegister}>
            Start a free trial <span aria-hidden="true">→</span>
          </button>
        )}
      </section>
      <footer className="pricing-footer">
        <a href="/" onClick={navigate("/")}>
          <Wordmark />
        </a>
        <p>© 2026 co:struct</p>
        <nav>
          <button type="button" onClick={() => onNavigate("/legal/privacy")}>
            Privacy
          </button>
          <button type="button" onClick={() => onNavigate("/legal/terms")}>
            Terms
          </button>
        </nav>
      </footer>
      {billing && (
        <BillingDialog
          organization={billing.organization}
          initialPlan={billing.plan}
          initialDeployment={billing.deployment}
          initialCycle={billing.cycle}
          initialCreditPackId={billing.creditPackId}
          returnTo={checkoutReturnTo}
          onClose={() => setBilling(null)}
        />
      )}
      {supportOpen && (
        <SupportDialog
          organizationId={supportOrganization?.id}
          publicMode={!user}
          surface="pricing"
          onClose={() => setSupportOpen(false)}
        />
      )}
    </main>
  );
}

export default PricingPage;
