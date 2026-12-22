import { cookies } from "next/headers";

import { Landing } from "@/components/landing/landing";

export default async function Page() {
  // Only decides what the button says: the API checks the session itself on every request.
  const signedIn = (await cookies()).has("eap_session");
  return <Landing signedIn={signedIn} />;
}
