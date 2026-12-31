"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";

export default function OutageModal() {
    const [isOpen, setIsOpen] = useState(true);
    const pathname = usePathname();

    // Reopen whenever the user navigates to another page
    useEffect(() => {
        setIsOpen(true);
    }, [pathname]);

    // Allow Escape key to close the modal
    useEffect(() => {
        if (!isOpen) return;

        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                setIsOpen(false);
            }
        };

        window.addEventListener("keydown", handleKeyDown);

        return () => {
            window.removeEventListener("keydown", handleKeyDown);
        };
    }, [isOpen]);

    if (!isOpen) return null;

    return (
        <div
            className="fixed inset-0 z-9999 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
            onClick={() => setIsOpen(false)}
        >
            <div
                role="dialog"
                aria-modal="true"
                aria-labelledby="outage-title"
                aria-describedby="outage-description"
                className="relative w-full max-w-md rounded-2xl border border-white/10 bg-[#151515] p-7 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
            >
                {/* Close button */}
                <button
                    onClick={() => setIsOpen(false)}
                    aria-label="Close outage notification"
                    className="absolute right-4 top-4 flex h-8 w-8 items-center justify-center rounded-full text-gray-400 transition hover:bg-white/10 hover:text-white"
                >
                    <svg
                        xmlns="http://www.w3.org/2000/svg"
                        width="20"
                        height="20"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                    >
                        <path d="m18 6-12 12" />
                        <path d="m6 6 12 12" />
                    </svg>
                </button>

                {/* Warning icon */}
                <div className="mb-5 flex h-12 w-12 items-center justify-center rounded-xl bg-yellow-500/10 text-yellow-500">
                    <svg
                        xmlns="http://www.w3.org/2000/svg"
                        width="26"
                        height="26"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                    >
                        <path d="m10.3 3.9-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3.1l-8-14a2 2 0 0 0-3.4 0Z" />
                        <path d="M12 9v4" />
                        <path d="M12 17h.01" />
                    </svg>
                </div>

                {/* Content */}
                <h2
                    id="outage-title"
                    className="mb-3 text-2xl font-bold tracking-tight text-white"
                >
                    Service Outage
                </h2>

                <p
                    id="outage-description"
                    className="text-sm leading-relaxed text-gray-400"
                >
                    We are currently experiencing technical difficulties
                    affecting Slop Watch Sports. Our team is aware of the
                    issue and actively working on a fix.
                </p>

                <p className="mt-3 text-sm leading-relaxed text-gray-400">
                    We apologize for the inconvenience and appreciate
                    your patience while we work to restore normal service.
                </p>

                {/* Dismiss button */}
                <button
                    onClick={() => setIsOpen(false)}
                    className="mt-7 w-full rounded-lg bg-white px-5 py-3 text-sm font-semibold text-black transition hover:bg-gray-200"
                >
                    Got it
                </button>
            </div>
        </div>
    );
}