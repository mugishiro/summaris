variable "environment" {
  description = "Deployment environment (use dev)."
  type        = string
  default     = "dev"
}

variable "project_name" {
  description = "Project identifier used in resource names."
  type        = string
}

variable "dispatcher_arn" {
  description = "Lambda function to invoke for each scheduled feed."
  type        = string
}

variable "dispatcher_dlq_arn" {
  description = "SQS queue for failed deliveries to the dispatcher."
  type        = string
}

variable "sources" {
  description = "List of source schedules."
  type = list(object({
    id                  = string
    name                = string
    schedule_expression = string
    timezone            = optional(string)
    description         = optional(string)
    endpoint = optional(object({
      url = string
    }))
    settings = optional(object({
      threshold_seconds = optional(number)
      force_fetch       = optional(bool)
      max_new_items     = optional(number)
    }))
  }))
  default = []

  validation {
    condition = alltrue([
      for source in var.sources : try(source.settings.max_new_items, null) == null ? true : (
        source.settings.max_new_items >= 1 && source.settings.max_new_items <= 50 &&
        floor(source.settings.max_new_items) == source.settings.max_new_items
      )
    ])
    error_message = "max_new_items must be an integer between 1 and 50."
  }
}

variable "tags" {
  description = "Base tags to apply to resources."
  type        = map(string)
  default     = {}
}
