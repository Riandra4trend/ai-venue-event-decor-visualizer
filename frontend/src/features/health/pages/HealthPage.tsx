import { RefreshCw } from "lucide-react";
import type { FC, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { getErrorMessage, serverErrorReference } from "@/api/errors";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ErrorReference } from "@/components/ui/ErrorReference";
import { useDocumentTitle } from "@/lib/hooks";
import { HealthPanel } from "../components/HealthPanel";
import {
	HEALTH_MESSAGE_KEY,
	HEALTH_NAMESPACE,
	HEALTH_VIEW_STATUS,
} from "../constants";
import { useHealth } from "../hooks/useHealth";

const HealthPage: FC = (): ReactElement => {
	const { t } = useTranslation(HEALTH_NAMESPACE);
	const health = useHealth();
	const reference = serverErrorReference(health.error);
	useDocumentTitle(t(HEALTH_MESSAGE_KEY.TITLE));

	return (
		<section className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center gap-6 px-4 py-12">
			<h1 className="font-display text-2xl font-semibold text-fg">
				{t(HEALTH_MESSAGE_KEY.TITLE)}
			</h1>
			<Card padded>
				<HealthPanel {...health} />
			</Card>
			{health.status === HEALTH_VIEW_STATUS.DOWN && (
				<Alert tone="danger">
					{getErrorMessage(health.error)}
					{reference && <ErrorReference reference={reference} />}
				</Alert>
			)}
			<Button
				variant="secondary"
				onClick={health.refresh}
				loading={health.checking}
				leftIcon={<RefreshCw className="size-4" aria-hidden="true" />}
			>
				{t(HEALTH_MESSAGE_KEY.REFRESH)}
			</Button>
		</section>
	);
};

export default HealthPage;
