"use client";

import { useEffect } from "react";
import Link from "next/link";
import { RefreshCw, Home, AlertTriangle } from "lucide-react";

export default function GlobalError({
    error,
    reset,
}: {
    error: Error & { digest?: string };
    reset: () => void;
}) {
    useEffect(() => {
        console.error("Global application error:", error);
    }, [error]);

    return (
        <html lang="en">
            <body className="
                flex
                min-h-dvh
                flex-col
                bg-zinc-950
                text-white
            ">
                <main className="
                    flex
                    min-h-dvh
                    w-full
                    flex-col
                    items-center
                    justify-center
                    gap-8
                    px-6
                    py-16
                    text-center
                ">
                    <div className="flex flex-col items-center gap-4">
                        <div className="
                            flex
                            h-16
                            w-16
                            items-center
                            justify-center
                            rounded-full
                            border
                            border-red-500/20
                            bg-red-500/10
                            text-red-400
                        ">
                            <AlertTriangle size={30} />
                        </div>

                        <div className="space-y-2">
                            <h1 className="
                                text-7xl
                                font-bold
                                tracking-tight
                                sm:text-8xl
                            ">
                                500
                            </h1>

                            <h2 className="text-2xl font-semibold">
                                Something Went Wrong
                            </h2>
                        </div>

                        <p className="
                            max-w-md
                            text-sm
                            leading-relaxed
                            text-zinc-400
                            sm:text-base
                        ">
                            An unexpected error occurred while loading
                            this page. Please try again, or return to
                            the home page.
                        </p>
                    </div>

                    <div className="
                        flex
                        flex-col
                        items-center
                        gap-3
                        sm:flex-row
                    ">
                        <button
                            onClick={reset}
                            className="
                                inline-flex
                                items-center
                                justify-center
                                gap-2
                                rounded-lg
                                bg-white
                                px-6
                                py-3
                                text-sm
                                font-semibold
                                text-zinc-950
                                transition
                                hover:bg-zinc-200
                            "
                        >
                            <RefreshCw size={16} />
                            Try Again
                        </button>

                        <Link
                            href="/"
                            className="
                                inline-flex
                                items-center
                                justify-center
                                gap-2
                                rounded-lg
                                border
                                border-zinc-700
                                bg-zinc-900
                                px-6
                                py-3
                                text-sm
                                font-medium
                                text-zinc-200
                                transition
                                hover:bg-zinc-800
                            "
                        >
                            <Home size={16} />
                            Back to Home
                        </Link>
                    </div>

                    {error.digest && (
                        <p className="text-xs text-zinc-600">
                            Error reference: {error.digest}
                        </p>
                    )}
                </main>
            </body>
        </html>
    );
}