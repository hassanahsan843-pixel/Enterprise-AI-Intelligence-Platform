import { z } from "zod";

import { apiFetch } from "@/lib/api";

export const meSchema = z.object({
  email: z.string(),
  display_name: z.string(),
  permissions: z.array(z.string()),
  roles: z.array(z.string()),
  mfa_state: z.enum(["ok", "verify", "enroll"]),
});

export const loginSchema = z.object({ mfa_state: z.enum(["ok", "verify", "enroll"]) });

export const enrollSchema = z.object({
  otpauth_uri: z.string(),
  recovery_codes: z.array(z.string()),
});

export const fetchMe = () => apiFetch("/api/v1/users/me", meSchema);
