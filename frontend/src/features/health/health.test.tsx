import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { APP_VERSION } from "@/lib/version";
import { mockFetch, renderWithProviders } from "@/test/utils";
import HealthPage from "./pages/HealthPage";

describe("HealthPage", () => {
	it("shows the web and API versions without sending the session", async (): Promise<void> => {
		const http = mockFetch([
			{
				method: "GET",
				path: "/api/health",
				body: { status: "ok", version: "9.9.9" },
			},
		]);
		renderWithProviders(<HealthPage />, { route: "/health" });
		expect(
			await screen.findByText("Semua sistem berjalan normal"),
		).toBeInTheDocument();
		expect(screen.getByText("9.9.9")).toBeInTheDocument();
		expect(screen.getByText(APP_VERSION)).toBeInTheDocument();
		expect(http.calls[0]?.headers.get("Authorization")).toBeNull();
	});

	it("explains an unreachable service and shows the reference id", async (): Promise<void> => {
		mockFetch([
			{
				method: "GET",
				path: "/api/health",
				status: 503,
				body: {
					error: {
						code: "service_unavailable",
						message:
							"Layanan sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
						details: null,
						request_id: "req-503",
					},
				},
			},
		]);
		renderWithProviders(<HealthPage />, { route: "/health" });
		expect(
			await screen.findByText("Layanan tidak dapat dijangkau"),
		).toBeInTheDocument();
		expect(
			screen.getByText(
				"Layanan sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
			),
		).toBeInTheDocument();
		expect(screen.getByText(/req-503/)).toBeInTheDocument();
	});
});
