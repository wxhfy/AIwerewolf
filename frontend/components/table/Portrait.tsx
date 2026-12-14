import Image from "next/image";

// 仅按公开的席位或头像序号选图，身份变化不影响外观。
export default function Portrait({ seat, className = "face" }: { seat: number; className?: string }) {
  const number = Number.isInteger(seat) && seat >= 1 && seat <= 12 ? seat : 1;
  return (
    <Image
      className={className}
      alt=""
      src={`/moon/portraits/${number}.webp`}
      width={384}
      height={384}
      unoptimized
      draggable={false}
    />
  );
}
