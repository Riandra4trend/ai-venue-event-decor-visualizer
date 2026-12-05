export const PROXY_MESSAGE = {
	id: {
		SERVICE_UNAVAILABLE:
			"Layanan sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
	},
	en: {
		SERVICE_UNAVAILABLE:
			"The service is temporarily unavailable. Please try again shortly.",
	},
} as const;

export type TProxyLocale = keyof typeof PROXY_MESSAGE;

const DEFAULT_LOCALE: TProxyLocale = "id";
const QUALITY_PARAM = "q=";
const MAX_LANGUAGE_PARTS = 32;

const LOCALE_ALIASES: Readonly<Record<string, TProxyLocale>> = {
	id: "id",
	in: "id",
	en: "en",
};

type TLanguageCandidate = {
	locale: TProxyLocale;
	quality: number;
	index: number;
};

const toCandidate = (
	part: string,
	index: number,
): TLanguageCandidate | null => {
	const [tag = "", ...params] = part.split(";");
	const primary = tag.trim().toLowerCase().split(/[-_]/)[0] ?? "";
	const locale = LOCALE_ALIASES[primary];
	const quality = params
		.map((param): string => param.trim().toLowerCase())
		.find((param): boolean => param.startsWith(QUALITY_PARAM));
	const weight =
		quality === undefined ? 1 : Number(quality.slice(QUALITY_PARAM.length));
	return locale === undefined || !(weight > 0)
		? null
		: { locale, quality: weight, index };
};

export const pickLocale = (acceptLanguage: string | null): TProxyLocale => {
	const ranked = (acceptLanguage ?? "")
		.split(",")
		.slice(0, MAX_LANGUAGE_PARTS)
		.map(toCandidate)
		.filter((candidate): candidate is TLanguageCandidate => candidate !== null)
		.sort((a, b): number => b.quality - a.quality || a.index - b.index);
	return ranked[0]?.locale ?? DEFAULT_LOCALE;
};
