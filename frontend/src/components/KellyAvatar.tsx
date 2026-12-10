// Kelly's portrait: a smiling woman in a blue "K" shirt beside a rising green arrow, cropped
// to her bust from a generated illustration. 256 px for every use (36 px at most, so sharp on
// a retina screen); the favicon (app/icon.jpg) is the same crop at 64 px.
import Image from "next/image";

export default function KellyAvatar({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={`flex shrink-0 overflow-hidden rounded-[28%] shadow-sm ${className}`}
    >
      {/* sizes: shown at 36 px at most, so Next serves a small copy, not its 640 px default. */}
      <Image
        src="/kelly.jpg"
        alt=""
        width={256}
        height={256}
        sizes="36px"
        className="h-full w-full"
      />
    </span>
  );
}
