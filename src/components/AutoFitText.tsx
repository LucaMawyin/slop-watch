
"use client";

import { useEffect, useRef, useState } from "react";

type AutoFitTextProps = {
    children: React.ReactNode;
    minFontSize?: number;
    maxFontSize?: number;
    className?: string;
    group?: string;
};

const groupSizes = new Map<string, Set<(size: number) => void>>();

export default function AutoFitText({
    children,
    minFontSize = 14,
    maxFontSize = 36,
    className = "",
    group,
}: AutoFitTextProps) {
    const [fontSize, setFontSize] = useState(maxFontSize);
    const containerRef = useRef<HTMLDivElement>(null);
    const textRef = useRef<HTMLSpanElement>(null);

    useEffect(() => {
        const container = containerRef.current;
        const text = textRef.current;

        if (!container || !text) return;

        let groupCallbacks: Set<(size: number) => void> | undefined;

        if (group) {
            if (!groupSizes.has(group)) {
                groupSizes.set(group, new Set());
            }

            groupCallbacks = groupSizes.get(group)!;
            groupCallbacks.add(setFontSize);
        }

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

            if (groupCallbacks) {
                groupCallbacks.forEach(callback => callback(best));
            } else {
                setFontSize(best);
            }
        };

        const observer = new ResizeObserver(resizeText);
        observer.observe(container);

        resizeText();

        return () => {
            observer.disconnect();

            if (groupCallbacks) {
                groupCallbacks.delete(setFontSize);

                if (groupCallbacks.size === 0) {
                    groupSizes.delete(group!);
                }
            }
        };
    }, [children, minFontSize, maxFontSize, group]);

    return (
        <div ref={containerRef} className={`w-full min-w-0 ${className}`}>
            <span
                ref={textRef}
                style={{ fontSize: `${fontSize}px` }}
                className="block wrap-normal font-bold w-fit min-w-0"
            >
                {children}
            </span>
        </div>
    );
}
