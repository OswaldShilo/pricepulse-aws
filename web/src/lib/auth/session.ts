/**
 * AUTH PLACEHOLDER: Cognito goes here.
 *
 * There is no sign-in yet. When Cognito is added:
 *  1. Wrap the app in an auth provider (e.g. Amplify `Authenticator` or a hosted-UI redirect) in
 *     `src/components/providers.tsx`, and gate `src/app/(console)/layout.tsx` on a signed-in user.
 *  2. Make `getSession()` read the Cognito ID token (name, `custom:role`, `custom:store_id`).
 *  3. Make `getAuthHeaders()` return `{ Authorization: idToken }` so the live adapter sends it to
 *     API Gateway (Cognito authorizer). The live adapter already calls this on every request.
 */

export type Role = "manager" | "cashier";

export interface Session {
  name: string;
  initials: string;
  role: Role;
  signedIn: boolean;
}

const ANONYMOUS: Session = { name: "Store manager", initials: "SM", role: "manager", signedIn: false };

export function getSession(): Session {
  return ANONYMOUS;
}

export async function getAuthHeaders(): Promise<Record<string, string>> {
  return {};
}
