from uuid import UUID

from fastapi.responses import JSONResponse


ERRORS = {
    "not_found": (404, "Запись не найдена."),
    "profile_unavailable": (503, "Локальный профиль недоступен. Проверьте миграции."),
    "database_unavailable": (503, "База данных недоступна или её схема не готова."),
    "invalid_request": (422, "Проверьте параметры запроса."),
    "invalid_host": (403, "Используйте локальный адрес приложения."),
    "invalid_origin": (403, "Действие доступно со страницы локального приложения."),
    "body_too_large": (413, "Запрос превышает допустимый размер."),
    "conflict": (409, "Операция в таком состоянии недоступна."),
    "request_key_conflict": (409, "Идентификатор уже использован для другого запроса."),
    "local_limit": (429, "Достигнут локальный лимит. Повторите позже."),
    "llm_not_configured": (503, "Укажите ключ и модель OpenAI в локальных настройках."),
    "llm_auth": (502, "OpenAI отклонил учётные данные или доступ к модели."),
    "llm_timeout": (504, "OpenAI не ответил вовремя. Запрос мог быть выполнен."),
    "llm_network": (502, "Ошибка связи с OpenAI. Запрос мог быть выполнен."),
    "llm_rate_limit": (429, "OpenAI сообщил о лимите. Повторите позднее."),
    "llm_rejected": (502, "OpenAI отклонил запрос или не вернул текст ответа."),
    "llm_unavailable": (502, "OpenAI сейчас не смог выполнить запрос."),
    "llm_interrupted": (503, "Запрос прервался. Его выполнение и расход у OpenAI неизвестны."),
    "internal_error": (500, "Не удалось завершить операцию."),
    "demo_failure": (409, "Запланированная ошибка первой демонстрационной попытки."),
    "job_interrupted": (409, "Аренда завершилась, лимит попыток исчерпан."),
    "job_error": (409, "Обработчик не смог завершить задание."),
    "interest_duplicate": (409, "В этой области уже есть тема с таким названием."),
    "interest_cycle": (422, "Выберите родителя вне этой темы и её поднаправлений."),
    "interest_catalog_read_only": (403, "Темы каталога можно оценивать. Их названия и структура доступны только для просмотра."),
    "interest_has_children": (409, "Сначала перенесите или удалите дочерние темы."),
    "interest_version_conflict": (409, "Тема изменилась после открытия. Загрузите актуальную версию перед сохранением."),
    "portrait_version_conflict": (409, "Элемент портрета изменился. Сверьте черновик с актуальной версией."),
    "portrait_evidence_required": (422, "Добавьте доступное основание для наблюдения или гипотезы."),
    "portrait_duplicate_source": (422, "Оставьте только одну копию каждого основания."),
    "portrait_review_requires_hypothesis": (422, "Подтверждать или отклонять можно гипотезу."),
    "portrait_self_link": (422, "Для связи выберите другой элемент портрета."),
    "interview_session_gone": (410, "Беседа недоступна. Приватная беседа могла завершиться или истечь."),
    "interview_version_conflict": (409, "Беседа или кандидат изменились. Обновите данные перед повтором."),
    "interview_paused": (409, "Беседа приостановлена. Продолжите её, чтобы отправить сообщение."),
    "interview_permission_pending": (409, "Сначала выберите, разрешить или пропустить предложенную тему."),
    "interview_response_invalid": (502, "Ответ интервьюера не прошёл проверку. Можно повторить запрос явно."),
    "interview_source_conflict": (409, "Элемент портрета изменился. Уточните версию или примите кандидат как новую запись."),
    "interview_ack_required": (422, "Перед началом подтвердите условия выбранного режима."),
}


class Problem(Exception):
    def __init__(self, code: str, **details):
        self.code = code
        self.details = details
        super().__init__(code)


def problem_response(code: str, correlation_id: UUID, **details) -> JSONResponse:
    status, message = ERRORS[code]
    return JSONResponse(
        {"error": {"code": code, "message": message, "correlation_id": str(correlation_id), **details}},
        status_code=status,
    )
