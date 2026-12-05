import { lazy } from "react";
import type { FeatureRoute } from "@/app/types";

export const routes: FeatureRoute[] = [
	{
		path: "/health",
		Component: lazy(() => import("./pages/HealthPage")),
		layout: "public",
	},
];
