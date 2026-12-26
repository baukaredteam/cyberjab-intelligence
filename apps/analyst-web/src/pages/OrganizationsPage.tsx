import { useRef, useState, type KeyboardEvent } from "react";

import { CopyValue } from "../components/CopyValue";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import {
  useApproveRevision,
  useCommitInventory,
  useCommitPir,
  useCommitProfileImport,
  useCustomerHistory,
  useInventory,
  usePir,
  usePreviewProfileImport,
  useProfile,
  useUpdateProfile,
} from "../api/hooks";
import type { InventoryContent, PirRequirement } from "../api/client";
import { HistoryPanel } from "../features/customers/HistoryPanel";
import {
  EMPTY_FORM_VALUES,
  ImportDialog,
  contentFromFormValues,
  draftYaml,
  formValuesFromContent,
  type ImportMode,
  type ProfileFormValues,
} from "../features/customers/ImportDialog";
import { ProfilePanel } from "../features/customers/ProfilePanel";
import { PirPanel } from "../features/customers/PirPanel";
import { InventoryPanel } from "../features/customers/InventoryPanel";
import {
  MOVEMENT_KEYS,
  ORGANIZATION_TABS,
  nextTabIndex,
  type OrganizationTabKey,
} from "../features/customers/tabs";
import { useWorkspace } from "../workspace";

export function OrganizationsPage() {
  const {
    customers,
    customersStatus,
    customersError,
    customerId,
    setCustomerId,
    identity,
    devEmail,
    roles,
    meStatus,
  } = useWorkspace();

  const [activeTab, setActiveTab] = useState<OrganizationTabKey>("overview");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [dialogMode, setDialogMode] = useState<ImportMode | null>(null);
  const [importYaml, setImportYaml] = useState("");
  const [baseContent, setBaseContent] = useState<Record<string, unknown>>({});
  const [formValues, setFormValues] = useState<ProfileFormValues>(EMPTY_FORM_VALUES);

  const context = { identity, devEmail };
  const profile = useProfile(customerId, context);
  const pir = usePir(customerId, context);
  const inventory = useInventory(customerId, context);
  const history = useCustomerHistory(customerId, context);
  const approve = useApproveRevision(context);
  const commitPir = useCommitPir(context);
  const commitInventory = useCommitInventory(context);
  const previewImport = usePreviewProfileImport(context);
  const commitImport = useCommitProfileImport(context);
  const updateProfile = useUpdateProfile(context);

  if (customersStatus === "pending" || meStatus === "pending") {
    return <LoadingState label="Загрузка организаций…" />;
  }
  if (customersStatus === "error") {
    return <ErrorBanner error={customersError} />;
  }
  if (customers.length === 0) {
    return <EmptyState title="Нет доступных организаций" />;
  }

  const selected = customers.find((customer) => customer.id === customerId) ?? customers[0];
  const canApprove = roles.includes("REVIEWER");
  const canEdit = roles.includes("CUSTOMER_STEWARD");

  const handleTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (!MOVEMENT_KEYS.has(event.key)) {
      return;
    }
    event.preventDefault();
    const next = nextTabIndex(index, event.key, ORGANIZATION_TABS.length);
    const tab = ORGANIZATION_TABS[next];
    if (tab) {
      setActiveTab(tab.key);
      tabRefs.current[next]?.focus();
    }
  };

  const onApprove = (revisionId: string, rationale: string) => {
    if (!customerId) {
      return;
    }
    approve.mutate({ customerId, entityType: "profile", revisionId, rationale });
  };

  const onPirApprove = (revisionId: string, rationale: string) => {
    if (!customerId) {
      return;
    }
    approve.mutate({ customerId, entityType: "pir", revisionId, rationale });
  };

  const onPirCommit = (requirements: readonly PirRequirement[]) => {
    if (!customerId) {
      return;
    }
    commitPir.mutate({
      customerId,
      content: { requirements: [...requirements] },
      expectedRevision: pir.data?.current_revision?.revision_no ?? 0,
    });
  };

  const onInventoryApprove = (revisionId: string, rationale: string) => {
    if (!customerId) {
      return;
    }
    approve.mutate({ customerId, entityType: "inventory", revisionId, rationale });
  };

  const onInventoryCommit = (content: InventoryContent) => {
    if (!customerId) {
      return;
    }
    commitInventory.mutate({
      customerId,
      content,
      expectedRevision: inventory.data?.current_revision?.revision_no ?? 0,
    });
  };

  const currentRevision = profile.data?.current_revision ?? null;
  const expectedRevision = currentRevision?.revision_no ?? 0;
  const formContent = contentFromFormValues(baseContent, formValues);
  const previewDocument =
    dialogMode === "form" ? draftYaml(formContent, selected?.name ?? "") : importYaml;

  const resetDialogMutations = () => {
    previewImport.reset();
    commitImport.reset();
    updateProfile.reset();
  };

  const openDialog = (mode: ImportMode) => {
    const content = currentRevision?.content ?? {};
    setBaseContent(content);
    setFormValues(formValuesFromContent(content));
    setImportYaml(draftYaml(content, selected?.name ?? ""));
    resetDialogMutations();
    setDialogMode(mode);
  };

  const closeDialog = () => {
    setDialogMode(null);
    resetDialogMutations();
  };

  const handlePreview = () => {
    if (!customerId || !dialogMode) {
      return;
    }
    previewImport.mutate({ customerId, yaml: previewDocument });
  };

  const handleCommit = () => {
    if (!customerId || !dialogMode) {
      return;
    }
    if (dialogMode === "yaml") {
      commitImport.mutate(
        { customerId, yaml: importYaml, expectedRevision },
        { onSuccess: closeDialog },
      );
      return;
    }
    updateProfile.mutate(
      { customerId, content: formContent, expectedRevision },
      { onSuccess: closeDialog },
    );
  };

  return (
    <div className="page">
      <h1>Организации</h1>
      <p className="muted">
        Только организации, доступные текущей учётной записи.{" "}
        {canEdit
          ? "Роль CUSTOMER_STEWARD позволяет готовить изменения профиля."
          : "Режим только для чтения: роль CUSTOMER_STEWARD не выдана."}
      </p>

      <div className="org-layout">
        <ul className="org-list" aria-label="Доступные организации">
          {customers.map((customer) => (
            <li key={customer.id}>
              <button
                type="button"
                className={
                  customer.id === selected?.id
                    ? "org-list__item org-list__item--active"
                    : "org-list__item"
                }
                aria-pressed={customer.id === selected?.id}
                onClick={() => {
                  setCustomerId(customer.id);
                  setDialogMode(null);
                  resetDialogMutations();
                  commitPir.reset();
                  commitInventory.reset();
                }}
              >
                <strong>{customer.name}</strong>
                <small>{customer.sector ?? "неизвестно"}</small>
              </button>
            </li>
          ))}
        </ul>

        {selected ? (
          <section className="org-detail" aria-label={`Организация ${selected.name}`}>
            <header className="org-detail__head">
              <div>
                <small className="muted">Организация</small>
                <h2>{selected.name}</h2>
                <p className="muted">Отрасль: {selected.sector ?? "неизвестно"}</p>
              </div>
              <div className="org-detail__id">
                <TechnicalDetails summary="ID организации">
                  <CopyValue
                    value={selected.id}
                    label="ID организации"
                    display={`ID ${selected.id.slice(0, 8)}…`}
                  />
                </TechnicalDetails>
              </div>
            </header>

            <div className="tabs" role="tablist" aria-label="Разделы организации">
              {ORGANIZATION_TABS.map((tab, index) => (
                <button
                  key={tab.key}
                  ref={(element) => {
                    tabRefs.current[index] = element;
                  }}
                  type="button"
                  role="tab"
                  id={`org-tab-${tab.key}`}
                  aria-selected={activeTab === tab.key}
                  aria-controls={`org-panel-${tab.key}`}
                  tabIndex={activeTab === tab.key ? 0 : -1}
                  className={activeTab === tab.key ? "tab tab--active" : "tab"}
                  onClick={() => setActiveTab(tab.key)}
                  onKeyDown={(event) => handleTabKey(event, index)}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div
              className="tab-panel"
              role="tabpanel"
              id={`org-panel-${activeTab}`}
              aria-labelledby={`org-tab-${activeTab}`}
              tabIndex={0}
            >
              {activeTab === "overview" ? (
                <div className="panel" data-testid="overview-panel">
                  <h3>Обзор</h3>
                  <dl className="profile-fields">
                    <div className="profile-field">
                      <dt>Название</dt>
                      <dd>{selected.name}</dd>
                    </div>
                    <div className="profile-field">
                      <dt>Отрасль</dt>
                      <dd>{selected.sector ?? "неизвестно"}</dd>
                    </div>
                    <div className="profile-field">
                      <dt>Профиль</dt>
                      <dd>
                        {profile.data?.current_revision
                          ? `ревизия №${profile.data.current_revision.revision_no}`
                          : "неизвестно"}
                      </dd>
                    </div>
                    <div className="profile-field">
                      <dt>Одобрение</dt>
                      <dd>
                        {profile.data?.current_revision?.approval?.active
                          ? "одобрено"
                          : "требуется одобрение"}
                      </dd>
                    </div>
                  </dl>
                </div>
              ) : null}

              {activeTab === "profile" ? (
                <>
                  <ProfilePanel
                    status={profile.status}
                    error={profile.error}
                    profile={profile.data}
                    canApprove={canApprove}
                    canEdit={canEdit}
                    currentUserEmail={devEmail}
                    approving={approve.isPending}
                    approveError={approve.error}
                    onApprove={onApprove}
                    onOpenImport={() => openDialog("yaml")}
                    onOpenEditor={() => openDialog("form")}
                  />
                  {dialogMode ? (
                    <ImportDialog
                      mode={dialogMode}
                      yaml={importYaml}
                      values={formValues}
                      currentRevision={currentRevision}
                      preview={previewImport.data}
                      previewing={previewImport.isPending}
                      previewError={previewImport.error}
                      committing={commitImport.isPending || updateProfile.isPending}
                      commitError={
                        dialogMode === "yaml" ? commitImport.error : updateProfile.error
                      }
                      onModeChange={(mode) => {
                        setDialogMode(mode);
                        previewImport.reset();
                      }}
                      onYamlChange={(value) => {
                        setImportYaml(value);
                        previewImport.reset();
                      }}
                      onFormChange={(field, value) => {
                        setFormValues((previous) => ({ ...previous, [field]: value }));
                        previewImport.reset();
                      }}
                      onPreview={handlePreview}
                      onCommit={handleCommit}
                      onCancel={closeDialog}
                    />
                  ) : null}
                </>
              ) : null}

              {activeTab === "pir" ? (
                <PirPanel
                  status={pir.status}
                  error={pir.error}
                  pir={pir.data}
                  canApprove={canApprove}
                  canEdit={canEdit}
                  currentUserEmail={devEmail}
                  approving={approve.isPending}
                  approveError={approve.error}
                  committing={commitPir.isPending}
                  commitError={commitPir.error}
                  onApprove={onPirApprove}
                  onCommit={onPirCommit}
                />
              ) : null}

              {activeTab === "sources" ? (
                <InventoryPanel
                  status={inventory.status}
                  error={inventory.error}
                  inventory={inventory.data}
                  canApprove={canApprove}
                  canEdit={canEdit}
                  currentUserEmail={devEmail}
                  approving={approve.isPending}
                  approveError={approve.error}
                  committing={commitInventory.isPending}
                  commitError={commitInventory.error}
                  onApprove={onInventoryApprove}
                  onCommit={onInventoryCommit}
                />
              ) : null}

              {activeTab === "history" ? (
                <HistoryPanel
                  status={history.status}
                  error={history.error}
                  entries={history.data}
                />
              ) : null}
            </div>
          </section>
        ) : null}
      </div>
    </div>
  );
}
