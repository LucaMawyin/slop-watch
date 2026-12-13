"use client";

import { useEffect, useRef, useState } from "react";

type AutoFitTextProps = {
    children: React.ReactNode;
    minFontSize?: number;
    maxFontSize?: number;
    className?: string;
};

export default function AutoFitText({
    children,
    minFontSize = 14,
    maxFontSize = 36,
    className = "",
}: AutoFitTextProps) {

    const [fontSize, setFontSize] = useState(maxFontSize);
    const containerRef = useRef<HTMLDivElement>(null);
    const textRef = useRef<HTMLSpanElement>(null);

    useEffect(() => {
        const container = containerRef.current;
        const text = textRef.current;

        if (!container || !text) return;

        const resizeText = () => {
            const availableWidth = container.clientWidth;

            if (!availableWidth) return;

            let low = minFontSize;
            let high = maxFontSize;
            let best = minFontSize;

            while (low <= high) {
                const mid = Math.floor((low + high) / 2);

                text.style.fontSize = `${mid}px`;

                if (text.scrollWidth <= availableWidth) {
                    best = mid;
                    low = mid + 1;
                } else {
                    high = mid - 1;
                }
            }

            setFontSize(best);
        };

        const observer = new ResizeObserver(resizeText);

        observer.observe(container);

        resizeText();

        return () => observer.disconnect();
    }, [children, minFontSize, maxFontSize]);

    return (
        <div ref={containerRef} className={`w-full min-w-0 ${className}`}>
            <span
                ref={textRef}
                style={{ fontSize: `${fontSize}px` }}
                className="block wrap-normal font-bold"
            >
                {children}
            </span>
        </div>
    );
}