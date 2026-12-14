export type Row = Record<string, unknown> & { id: string };

export type Field = {
  name: string;
  label: string;
  type: "text" | "textarea" | "email" | "number" | "select" | "multi" | "checkbox" | "json";
  required?: boolean;
  options?: [value: string, label: string][];
  /** Load the options from a list endpoint; `label` is the property to show. */
  from?: { path: string; label: string };
  /** Offer the signed-in administrator's own permissions. */
  ownPermissions?: boolean;
  initial?: unknown;
};

export type Section = {
  title: string;
  permission: string;
  path: string;
  columns: [key: string, label: string][];
  create?: Field[];
  /** Fields that can be changed. Every one must be readable from the row, or be optional. */
  edit?: Field[];
  remove?: boolean;
  editable?: (row: Row) => boolean;
  action?: {
    label: string;
    path: (row: Row) => string;
    when: (row: Row) => boolean;
    /** Ask for what the action needs; null cancels. Without it the action sends no body. */
    body?: (row: Row) => Record<string, unknown> | null;
    /** The path, when it depends on the answer too. */
    pathWith?: (row: Row, body: Record<string, unknown>) => string;
  };
  /** Where new items are posted, when that is not `path`. */
  createPath?: string;
  note?: string;
};

const CLEARANCE: [string, string][] = [
  ["0", "Public"],
  ["1", "Internal"],
  ["2", "Confidential"],
  ["3", "Restricted"],
];
const department: Field = {
  name: "department_id",
  label: "Department",
  type: "select",
  from: { path: "/api/v1/admin/departments", label: "name" },
};
const roles: Field = {
  name: "role_ids",
  label: "Roles",
  type: "multi",
  from: { path: "/api/v1/admin/roles", label: "name" },
};
const text = (name: string, label: string): Field => ({
  name,
  label,
  type: "text",
  required: true,
});

const roleFields: Field[] = [
  text("name", "Name"),
  { name: "description", label: "Description", type: "text" },
  { name: "permissions", label: "Permissions", type: "multi", ownPermissions: true },
];
const departmentFields: Field[] = [
  text("name", "Name"),
  text("code", "Code"),
  { ...department, name: "parent_id", label: "Parent" },
];
const policyFields: Field[] = [
  text("name", "Name"),
  {
    name: "effect",
    label: "Effect",
    type: "select",
    required: true,
    options: [
      ["allow", "Allow"],
      ["deny", "Deny"],
    ],
    initial: "deny",
  },
  {
    name: "resource_type",
    label: "Applies to",
    type: "select",
    required: true,
    options: [["document", "Documents"]],
    initial: "document",
  },
  { name: "condition", label: "Condition (JSON)", type: "json", required: true },
  { name: "priority", label: "Priority", type: "number", initial: 100 },
  { name: "enabled", label: "Enabled", type: "checkbox", initial: true },
];
const modelFields: Field[] = [
  {
    name: "provider_id",
    label: "Provider",
    type: "select",
    required: true,
    from: { path: "/api/v1/admin/models/providers", label: "name" },
  },
  {
    name: "purpose",
    label: "Purpose",
    type: "select",
    required: true,
    options: [["chat", "chat"]],
    initial: "chat",
  },
  text("model_name", "Model name"),
  { ...text("version", "Version"), initial: "1" },
  {
    name: "data_policy",
    label: "Data policy",
    type: "select",
    required: true,
    options: [
      ["external_allowed", "External allowed"],
      ["private_only", "Private only"],
    ],
    initial: "private_only",
  },
  {
    name: "status",
    label: "Status",
    type: "select",
    required: true,
    options: [
      ["candidate", "Candidate"],
      ["active", "Active"],
      ["deprecated", "Deprecated"],
    ],
    initial: "active",
  },
  { name: "cost_input_per_1k", label: "Cost per 1k input", type: "number", initial: 0 },
  { name: "cost_output_per_1k", label: "Cost per 1k output", type: "number", initial: 0 },
  { name: "is_default", label: "Default", type: "checkbox" },
  {
    name: "params",
    label: 'Parameters (JSON). {"tier": "fast"} or {"tier": "strong"} routes easy or hard questions here',
    type: "json",
    initial: {},
  },
];

const connectorFields: Field[] = [
  text("name", "Name"),
  {
    name: "kind",
    label: "Source",
    type: "select",
    required: true,
    options: [
      ["folder", "Folder on the server"],
      ["s3", "S3-compatible bucket"],
      ["sharepoint", "SharePoint (needs credentials)"],
      ["gdrive", "Google Drive (needs credentials)"],
      ["onedrive", "OneDrive (needs credentials)"],
    ],
    initial: "folder",
  },
  {
    name: "config",
    label: 'Settings (JSON), e.g. {"path": "hr", "acl": ["tenant"], "delete_missing": false}',
    type: "json",
    required: true,
    initial: { path: "", acl: ["tenant"] },
  },
  { name: "enabled", label: "Enabled", type: "checkbox", initial: true },
];

export const SECTIONS: Record<string, Section> = {
  users: {
    title: "Users",
    permission: "users.manage",
    path: "/api/v1/admin/users",
    columns: [
      ["display_name", "Name"],
      ["email", "Email"],
      ["status", "Status"],
      ["clearance_level", "Clearance"],
    ],
    create: [
      { name: "email", label: "Email", type: "email", required: true },
      text("display_name", "Name"),
      department,
      { name: "clearance_level", label: "Clearance", type: "select", options: CLEARANCE, initial: 1 },
      roles,
    ],
    edit: [
      text("display_name", "Name"),
      {
        name: "status",
        label: "Status",
        type: "select",
        options: [
          ["active", "Active"],
          ["disabled", "Disabled"],
        ],
      },
      department,
      { name: "clearance_level", label: "Clearance", type: "select", options: CLEARANCE },
      { ...roles, label: "Replace roles (leave empty to keep)" },
    ],
    remove: true,
    note: "New users are emailed a link to set a password.",
  },
  roles: {
    title: "Roles",
    permission: "roles.manage",
    path: "/api/v1/admin/roles",
    columns: [
      ["name", "Name"],
      ["system", "Built in"],
      ["permissions", "Permissions"],
    ],
    create: roleFields,
    edit: roleFields,
    remove: true,
    editable: (row) => !row.system,
  },
  departments: {
    title: "Departments",
    permission: "departments.manage",
    path: "/api/v1/admin/departments",
    columns: [
      ["name", "Name"],
      ["code", "Code"],
    ],
    create: departmentFields,
    edit: departmentFields,
    remove: true,
  },
  groups: {
    title: "Groups",
    permission: "departments.manage",
    path: "/api/v1/admin/groups",
    columns: [
      ["name", "Name"],
      ["source", "Source"],
    ],
    create: [
      text("name", "Name"),
      {
        name: "member_ids",
        label: "Members",
        type: "multi",
        from: { path: "/api/v1/admin/users", label: "email" },
      },
    ],
    remove: true,
    note: "To change members, delete the group and create it again.",
  },
  policies: {
    title: "Access policies",
    permission: "settings.manage",
    path: "/api/v1/admin/policies",
    columns: [
      ["name", "Name"],
      ["effect", "Effect"],
      ["priority", "Priority"],
      ["enabled", "Enabled"],
      ["condition", "Condition"],
    ],
    create: policyFields,
    edit: policyFields,
    remove: true,
  },
  documents: {
    title: "Documents",
    permission: "documents.manage",
    path: "/api/v1/documents",
    columns: [
      ["display_id", "ID"],
      ["title", "Title"],
      ["status", "Status"],
      ["classification", "Classification"],
    ],
    remove: true,
    note: "Only documents you can read are listed.",
  },
  pipelines: {
    title: "Processing jobs",
    permission: "pipelines.view",
    path: "/api/v1/admin/pipelines/jobs",
    columns: [
      ["stage", "Stage"],
      ["status", "Status"],
      ["attempt", "Attempt"],
      ["duration_ms", "Duration (ms)"],
      ["error_code", "Error"],
    ],
    action: {
      label: "Retry",
      path: (row) => `/api/v1/admin/pipelines/jobs/${row.id}/retry`,
      when: (row) => row.status === "failed" || row.status === "dead",
    },
  },
  models: {
    title: "Models",
    permission: "models.manage",
    path: "/api/v1/admin/models",
    columns: [
      ["model_name", "Model"],
      ["provider", "Provider"],
      ["purpose", "Purpose"],
      ["status", "Status"],
      ["is_default", "Default"],
      ["data_policy", "Data policy"],
    ],
    create: modelFields,
    edit: modelFields,
    remove: true,
    editable: (row) => !row.platform && row.purpose === "chat",
    note: "Platform models cannot be edited. Deleting a model retires it.",
  },
  audit: {
    title: "Audit log",
    permission: "audit.view",
    path: "/api/v1/admin/audit-logs",
    columns: [
      ["created_at", "Time"],
      ["action", "Action"],
      ["resource_type", "Resource"],
      ["outcome", "Outcome"],
      ["actor_user_id", "Actor"],
    ],
  },
  security: {
    title: "Security events",
    permission: "audit.view",
    path: "/api/v1/admin/security/events",
    columns: [
      ["created_at", "Time"],
      ["action", "Action"],
      ["resource_type", "Resource"],
      ["actor_user_id", "Actor"],
    ],
  },
  connectors: {
    title: "Connectors",
    permission: "settings.manage",
    path: "/api/v1/admin/connectors",
    columns: [
      ["name", "Name"],
      ["kind", "Source"],
      ["enabled", "Enabled"],
      ["config", "Settings"],
    ],
    create: connectorFields,
    edit: connectorFields,
    remove: true,
    action: {
      label: "Sync now",
      path: (row) => `/api/v1/admin/connectors/${row.id}/sync`,
      when: (row) => Boolean(row.enabled) && (row.kind === "folder" || row.kind === "s3"),
    },
    note:
      "Folders must sit under the server's connector root; buckets must be on its allow list. " +
      "Each sync adds new files, versions changed ones and skips the rest. Cloud sources need " +
      "credentials and network access this installation does not have.",
  },
  prompts: {
    title: "Prompts",
    permission: "prompts.manage",
    path: "/api/v1/admin/prompts",
    columns: [
      ["key", "Key"],
      ["description", "Description"],
      ["active_version", "Active version"],
    ],
    create: [
      text("key", "Key"),
      { name: "description", label: "Description", type: "text" },
      { ...text("body", "Template"), type: "textarea" },
    ],
    edit: [
      text("key", "Key"),
      { name: "description", label: "Description", type: "text" },
      { ...text("body", "New version of the template"), type: "textarea" },
    ],
    remove: true,
    editable: (row) => !row.platform,
    action: {
      label: "Activate",
      when: () => true,
      path: (row) => `/api/v1/admin/prompts/${row.id}`,
      body: () => {
        const version = window.prompt("Version to activate")?.trim();
        const run = version && window.prompt("ID of a passing evaluation run")?.trim();
        return version && run ? { version, eval_run_id: run } : null;
      },
      pathWith: (row, body) => `/api/v1/admin/prompts/${row.id}/versions/${body.version}/activate`,
    },
    note:
      "Saving adds a draft version. A version goes live only with a finished evaluation run " +
      "that passed its gates. Deleting retires every version.",
  },
  datasets: {
    title: "Evaluation sets",
    permission: "evaluations.run",
    path: "/api/v1/admin/evaluations/datasets",
    columns: [
      ["name", "Name"],
      ["version", "Version"],
      ["category_counts", "Cases"],
    ],
    create: [
      text("name", "Name"),
      { name: "version", label: "Version", type: "number", initial: 1 },
      {
        name: "cases",
        label:
          'Cases (JSON): [{"category": "factual", "question": "…", "expected_doc_ids": ["…"]}, ' +
          '{"category": "none", "question": "…", "must_abstain": true}]',
        type: "json",
        required: true,
        initial: [],
      },
    ],
  },
  evaluations: {
    title: "Evaluation runs",
    permission: "evaluations.run",
    path: "/api/v1/admin/evaluations/runs",
    createPath: "/api/v1/admin/evaluations/run",
    columns: [
      ["created_at", "Started"],
      ["status", "Status"],
      ["gate_passed", "Gates passed"],
      ["summary", "Results"],
    ],
    create: [
      {
        name: "dataset_id",
        label: "Evaluation set",
        type: "select",
        required: true,
        from: { path: "/api/v1/admin/evaluations/datasets", label: "name" },
      },
      {
        name: "suite",
        label: "Suite",
        type: "select",
        required: true,
        options: [
          ["retrieval", "Retrieval"],
          ["smoke", "Smoke"],
        ],
        initial: "retrieval",
      },
      { name: "config", label: "Settings (JSON)", type: "json", initial: {} },
    ],
    note:
      "Runs score retrieval for each case as the persona it names: recall, precision, MRR, " +
      "nDCG, abstention and any document a persona should not have seen.",
  },
};
