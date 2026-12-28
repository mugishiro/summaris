{
  "widgets": [
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Dispatcher Lambda Activity",
        "region": "${region}",
        "metrics": [
          [ "AWS/Lambda", "Invocations", "FunctionName", "${dispatcher_name}" ],
          [ ".", "Errors", ".", ".", { "yAxis": "right" } ],
          [ ".", "Throttles", ".", ".", { "yAxis": "right" } ]
        ],
        "stat": "Sum",
        "view": "timeSeries",
        "period": 300,
        "yAxis": {
          "left": { "label": "Invocations" },
          "right": { "label": "Errors/Throttles" }
        }
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Worker Lambda Activity",
        "region": "${region}",
        "metrics": [
          [ "AWS/Lambda", "Invocations", "FunctionName", "${queue_worker_name}" ],
          [ ".", "Errors", ".", ".", { "yAxis": "right" } ]
        ],
        "stat": "Sum",
        "view": "timeSeries",
        "period": 300,
        "yAxis": {
          "left": { "label": "Invocations" },
          "right": { "label": "Errors" }
        }
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Dispatcher Asynchronous Failures",
        "region": "${region}",
        "metrics": [
          [ "AWS/Lambda", "AsyncEventsDropped", "FunctionName", "${dispatcher_name}" ],
          [ ".", "DestinationDeliveryFailures", ".", "." ]
        ],
        "stat": "Sum",
        "view": "timeSeries",
        "period": 300
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Lambda Duration (p95)",
        "region": "${region}",
        "metrics": [
          [ "AWS/Lambda", "Duration", "FunctionName", "${content_api_name}", { "stat": "p95" } ],
          [ ".", ".", "FunctionName", "${summarizer_name}", { "stat": "p95" } ],
          [ ".", ".", "FunctionName", "${dispatcher_name}", { "stat": "p95" } ],
          [ ".", ".", "FunctionName", "${queue_worker_name}", { "stat": "p95" } ]
        ],
        "view": "timeSeries",
        "period": 300
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Lambda Errors",
        "region": "${region}",
        "metrics": [
          [ "AWS/Lambda", "Errors", "FunctionName", "${content_api_name}" ],
          [ ".", ".", "FunctionName", "${summarizer_name}" ],
          [ ".", ".", "FunctionName", "${dispatcher_name}" ],
          [ ".", ".", "FunctionName", "${queue_worker_name}" ]
        ],
        "stat": "Sum",
        "view": "timeSeries",
        "period": 300
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "Raw Queue Depth",
        "region": "${region}",
        "metrics": [
          [ "AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", "${raw_queue_name}" ],
          [ ".", "ApproximateAgeOfOldestMessage", ".", ".", { "yAxis": "right" } ]
        ],
        "stat": "Average",
        "view": "timeSeries",
        "period": 300,
        "yAxis": {
          "left": { "label": "Messages" },
          "right": { "label": "Oldest Age (s)" }
        }
      }
    },
    {
      "type": "metric",
      "width": 12,
      "height": 6,
      "properties": {
        "title": "DynamoDB Latency",
        "region": "${region}",
        "metrics": [
          [ "AWS/DynamoDB", "SuccessfulRequestLatency", "TableName", "${summary_table_name}", { "stat": "p95" } ]
        ],
        "view": "timeSeries",
        "period": 300
      }
    }
  ]
}
