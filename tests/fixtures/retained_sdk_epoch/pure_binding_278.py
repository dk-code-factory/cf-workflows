def pure_binding(root,scope,target,config_sha256,value,report,*,archive=False,_incomplete=False):
    original=Path(value['intent']['derived_root'])
    suffix=Path('installed-sessions')/root.name/'packages'/original.name
    admission.require(original.is_absolute() and original.parts[-len(suffix.parts):]==suffix.parts and
        str(original)==value['intent']['derived_root'] and '..' not in original.parts and
        (archive or original.parent.parent==root),'selected.session','original package suffix differs')
    expected,report_scope,_=session(root,scope,value['intent']['inputs'],value['correlation_key'],value['purpose'],
                                  original_root=original.parent.parent)
    admission.require({key:item for key,item in value.items() if key!='expected_pure_identity'}==expected and
        value.get('expected_pure_identity',report['identity'])==report['identity'] and
        report['inputs_digest']==component_controls.digest(value['intent']['inputs'],'dispatcher-pure-v1') and
        report['config_sha256']==config_sha256 and report['selected_role']=='configuration-validator',
        'selected.session','original pure input differs')
    providers={'configuration-validator':admission.CLAUDE_PROVIDER}
    if value['purpose']=='validation':
        definition_sha=target['manifest']['source_files'][validator_binding.DEFINITION]['sha256']
        if not _incomplete:
            definition=admission.read_file(Path(target['root']),validator_binding.DEFINITION,'selected.validator')
            admission.require(hashlib.sha256(definition).hexdigest()==definition_sha,'selected.session','definition differs')
        binding=scoped_admission.binding(report,scope=report_scope,
            definition_sha256=definition_sha,providers=providers,purpose='validation')
        admission.require(binding['occurrence']['coordinate']=='workflows/assess-validate.yml/jobs/validate/steps/1' and
            binding['occurrence']['effective_controls']['turn_ceiling']<=8,'selected.session','validator coordinates differ')
    else:
        binding=scoped_admission.question_binding(report,scope=report_scope,providers=providers)
        admission.require(binding['boundary']['coordinate']=='workflows/assess-clarify.yml/jobs/clarify/steps/1',
                          'selected.session','question coordinates differ')
    return binding
