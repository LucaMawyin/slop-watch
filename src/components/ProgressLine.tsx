
import { useEffect, useState } from "react";

export default function ProgressLine(props: { 
    progress: number, 
    progressColour: string,
}) {

    const [scale, setScale] = useState(0);

    useEffect(() => {
        requestAnimationFrame(() => {
            setScale(Math.max(0, Math.min(1, props.progress)));
        });
    }, [props.progress]);

    return (
        <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-800">
            <div
                className="
                    h-full
                    w-full
                    rounded-full
                    origin-left
                    transition-transform
                    duration-1000
                    ease-out
                "
                style={{
                    backgroundColor: props.progressColour,
                    transform: `scaleX(${scale})`,
                }}
            />
        </div>
    );
}
