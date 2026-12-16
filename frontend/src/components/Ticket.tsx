import type { ReactNode } from "react";
import { prettyModel } from "../api";
import type { Ticket as TicketData } from "../tickets";
import "./Ticket.css";

const STATUS_TEXT = {
  waiting: "Waiting",
  cooking: "Cooking",
  done: "Done",
  failed: "Didn't finish",
  "needs-you": "Needs your OK",
} as const;

export default function Ticket({ ticket, number, children }: { ticket: TicketData; number: number; children?: ReactNode }) {
  return (
    <li className={`ticket paper torn drop-in is-${ticket.status}`}>
      <span className="ticket-clip" aria-hidden="true" />
      <div className="ticket-head">
        <span>No. {number}</span>
        <span className="ticket-status">{STATUS_TEXT[ticket.status]}</span>
      </div>
      <h3 className="ticket-station">{ticket.station}</h3>
      <p className="ticket-title">{ticket.title}</p>
      {ticket.lines.length > 0 && (
        <ul className="ticket-lines">
          {ticket.lines.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ul>
      )}
      {(ticket.model || ticket.seconds) && (
        <p className="ticket-meta">
          {prettyModel(ticket.model ?? "")}
          {ticket.seconds ? <span>{ticket.seconds}s</span> : null}
        </p>
      )}
      {ticket.switchReason && <p className="ticket-switch">Backup model took over after a {ticket.switchReason}.</p>}
      {ticket.output && (
        <details className="ticket-output">
          <summary>Read the note</summary>
          <p>{ticket.output}</p>
        </details>
      )}
      {children}
    </li>
  );
}
