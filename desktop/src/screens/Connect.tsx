import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Mark } from "../components/Mark";
import { Button, Field, Note } from "../components/ui";
import { message } from "../lib/api";
import { connectionFor, inApp, remember } from "../lib/connection";
import { startLive } from "../lib/live";
import { useStore } from "../lib/store";

/** Показывается, пока демона нет. В приложении он поднимается сам, в браузере нужны порт и токен. */
export function Connect() {
  const client = useQueryClient();
  const link = useStore((state) => state.link);
  const problem = useStore((state) => state.problem);
  const [port, setPort] = useState("47821");
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="flex h-full items-center justify-center p-6">
      <div className="flex w-full max-w-md flex-col gap-4">
        <div className="flex items-center gap-3 text-xl font-semibold">
          <Mark size={28} />
          vibe-relay
        </div>
        {inApp || link === "connecting" ? (
          <>
            <p className="text-ink-2">Starting the relay service on this computer.</p>
            {problem && <Note tone="bad">{problem}</Note>}
          </>
        ) : (
          <form
            className="flex flex-col gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              try {
                remember(connectionFor(Number(port), token));
                setError(null);
                startLive(client);
              } catch (failure) {
                setError(message(failure));
              }
            }}
          >
            <p className="text-ink-2">
              Run <code className="code text-ink">vibe daemon</code> in a terminal. It writes the port and the session token to{" "}
              <code className="code text-ink">~/.vibe_relay/daemon.json</code>.
            </p>
            <Field label="Port">{(id) => <input id={id} className="field" inputMode="numeric" value={port} onChange={(event) => setPort(event.target.value)} />}</Field>
            <Field label="Session token">
              {(id) => <input id={id} type="password" autoComplete="off" className="field" value={token} onChange={(event) => setToken(event.target.value)} />}
            </Field>
            {(error ?? problem) && <Note tone="bad">{error ?? problem}</Note>}
            <Button look="primary" type="submit" className="self-start">
              Connect
            </Button>
          </form>
        )}
      </div>
    </div>
  );
}
