#cloud-config
write_files:
  - path: /opt/zoobot/config.env
    permissions: '0644'
    content: |
      AGENT_ENDPOINT_OCID=${agent_endpoint_ocid}
      IAM_HELPER_FN_OCID=${iam_helper_fn_ocid}
      URL_FETCHER_FN_OCID=${url_fetcher_fn_ocid}
      PARENT_COMPARTMENT_OCID=${parent_compartment_ocid}
      APP_COMPARTMENT_OCID=${app_compartment_ocid}
      SECRETS_COMPARTMENT_OCID=${secrets_compartment_ocid}
      ATTACKER_USER_OCID=${attacker_user_ocid}
      ATTACKER_GROUP_NAME=${attacker_group_name}
      DYNAMIC_GROUP_NAME=${dynamic_group_name}
      NAMESPACE=${namespace}
      RAG_BUCKET_NAME=${rag_bucket_name}
      FLAG_BUCKET_NAME=${flag_bucket_name}
      DATA_SOURCE_OCID=${data_source_ocid}
      REGION=${region}
