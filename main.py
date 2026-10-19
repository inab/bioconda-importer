import os
import logging
import argparse
import sys
import copy

from glob import glob
from pathlib import Path

import ruamel.yaml
import bioconda_utils.recipe as brecipe 

from utils import push_entry, connect_db, add_metadata_to_entry

logger = logging.getLogger(__name__)

def get_tool_names(subdirectories):
    tool_names_subs_raw = []
    for directory in subdirectories:
        name = directory.split('/')[-2]
        tool_names_subs_raw.append(name)
    return(tool_names_subs_raw)

def retrieve_packages_metadata(tool, recipes_path):
    '''
    Returns one entry per (package, type). A package that is both a library
    and a command-line tool yields two entries, one for each type.
    '''
    inst_dicts = extract_metadata(tool,recipes_path)
    entries = []

    if inst_dicts:
        for inst_dict in inst_dicts:

            # version
            if inst_dict.get('package'):
                if inst_dict['package'].get('name')==inst_dict.get('name'):
                    inst_dict['version'] = inst_dict['package'].get('version')

            #type
            for type_ in sorted(get_type(inst_dict)):
                entry = copy.deepcopy(inst_dict)
                entry['@type'] = type_
                entries.append(entry)


    else:
        logger.warning(f"Error with {tool} - parsing")
        logger.warning('Empty inst_dict')

    return(entries)

def extract_metadata(package, recipes_path):
    insts = []
    try:
        # bioconda_utils expects a Path and a list of package patterns.
        # load_parallel_iter is a generator, so loading errors are raised
        # while iterating, which must happen inside the try.
        for a in brecipe.load_parallel_iter(Path(recipes_path), [package]):
            a.render
            a.meta['name'] = package
            if a.meta.get('package'):
                if a.meta['package'].get('name'):
                    a.meta['name']=a.meta['package']['name']

            insts.append(a.meta)
    except Exception as e:
        logger.warning(f"error with {package} - parsing")
        logger.warning(e)
        return([])

    return(insts)

def get_type(tool):
    '''
    Tool type can be inferred from the recipe yaml file. 
    Decision tree to get the type of the tool:

    If test:
        If test.imports: 
            Lib
        If test.commands: 
            CMD
        If source_files:
            CMD
    Else:
        If build.entrypoints: 
            CMD
        Else-If (python OR perl OR r-base) in requirements.host:
            If (python OR perl OR r-base) in requirements.run:
                Lib
        Else:
            CMD
    '''

    type_ = set()
    type_ = check_tool_in_bioconductor(tool, type_)

    if tool.get('test'):
        type_ = check_tool_in_test(tool.get('test'), type_)
        
    else:
        if tool.get('build'):
            type_ = check_tool_in_build(tool.get('build'), type_)
            
        elif tool.get('requirements'):
            type_ = check_tool_host_target(tool.get('requirements'), type_)
            
    if len(type_) == 0:
        type_.add('cmd')

    return(type_)


def check_tool_in_bioconductor(tool, type_):
    '''
    If bioconductor in name and urls:
        Lib
    '''

    def check_bioc_in_name(tool_name):
        if 'bioconductor-' in tool_name:
            bioconductor = True
        else:
            bioconductor = False
        
        return(bioconductor)
    
    def check_bioc_in_source(tool_source, bioconductor):
        if tool_source:
            # source can be a list or a dict. The following handles it
            if isinstance(tool_source, ruamel.yaml.comments.CommentedMap):
                source = [tool_source]    
            elif isinstance(tool_source, ruamel.yaml.comments.CommentedSeq):
                source = tool_source
            else:
                source = []

            # source = list(s1, s2, ....)
            for l in source:
                if l.get('url'):
                    for url in l['url']:
                        if 'bioconductor' in url:
                            bioconductor = True
        
        return(bioconductor)

    def check_bioc_in_about(tool_about, bioconductor):
        if tool_about:
            if tool_about.get('home'):
                if 'bioconductor' in tool_about['home']:
                    bioconductor = True

        return(bioconductor)

    # Check if bioconductor in name, source and about
    bioconductor = check_bioc_in_name(tool.get('name'))
    bioconductor = check_bioc_in_source(tool.get('source'), bioconductor)
    bioconductor = check_bioc_in_about(tool.get('about'), bioconductor)
    
    if bioconductor == True:
        type_.add('lib')
    
    return(type_)

def check_tool_in_test(tool_test, type_):
    '''
    If test:
        If test.imports: 
            Lib
        If test.commands: 
            CMD
        If source_files:
            CMD
    '''
    if tool_test.get('commands'):
        if True not in ['$R' in command for command in tool_test['commands']]:
            type_.add('cmd')
    
    if tool_test.get('imports'):
        type_.add('lib')
    
    if tool_test.get('source_files'):
        type_.add('cmd')
    
    return(type_)

def check_tool_in_build(tool_build, type_):
    '''
    If build.entrypoints: 
            CMD
    '''
    if tool_build.get('entrypoints'):
        type_.add('cmd')
    return(type_)


def check_tool_host_target(tool_requirements, type_):
    '''
    Else-If (python OR perl OR r-base) in requirements.host:
            If (python OR perl OR r-base) in requirements.run:
                Lib
    '''
    if tool_requirements.get('host'):
        for host in tool_requirements['host']:
            if True in [lang in host for lang in ['r-base', 'python','perl'] ]:

                if tool_requirements.get('run'):
                    for run in tool_requirements.get('run'):
                        if True in [lang in run for lang in ['r-base', 'python','perl'] ]:
                            type_.add('lib')

    return(type_)

def process_recipes():
    try:
        # 0.1 Set up logger
        parser = argparse.ArgumentParser(
            description="Importer of Bioconda recipes"
        )
        parser.add_argument(
            "--loglevel", "-l",
            help=("Set the logging level"),
            default="INFO",
        )

        args = parser.parse_args()
        numeric_level = getattr(logging, args.loglevel.upper())

        # write to stdout instead of a file
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(numeric_level)
        logger.setLevel(numeric_level)

        # format log message
        formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
        handler.setFormatter(formatter)

        logger.addHandler(handler)
        logger.propagate = False

        logger.info("state_importation - 1")

        # 1. connect to DB/ get output file

        alambique = connect_db('alambique')

        # 2. List tool names in the directory
        recipes_path = os.getenv('RECIPES_PATH', './bioconda-recipes/recipes')        
        if not recipes_path:
            logger.info('RECIPES_PATH environment variable not set. Exiting importation.')
            
        else:
            subdirectories = glob("%s/*/"%(recipes_path))
            #logger.debug(f'subdirectories: {subdirectories}')
            tool_names_subs_raw = get_tool_names(subdirectories)
            
            logger.info('List of names obtained')
            logger.info('Number of tools: %s'%(len(tool_names_subs_raw)))
        
            # For each tool, extract metadata and push to DB/file
            logger.info('Processing metadata')

            for tool in tool_names_subs_raw:

                # 3. Process metadata
                inst_dicts = retrieve_packages_metadata(tool, recipes_path)

                for entry in inst_dicts:
    
                    identifier = f"bioconda_recipes/{entry.get('name')}/{entry.get('@type')}/{entry.get('version')}"
                    entry = {
                        "data": entry
                    }

                    entry['_id'] = identifier
                    entry['@data_source'] = 'bioconda_recipes'

                    document_w_metadata = add_metadata_to_entry(identifier, entry, alambique)
                    push_entry(document_w_metadata, alambique)
    

    except Exception as e:
        logging.exception("Exception occurred")
        logger.error(f"Error: {type(e).__name__}")
        logger.info("state_importation - 2")
        exit(1)
    
    else: 
        logger.info("state_importation - 0")
        exit(0)
    

if __name__=='__main__':
    # Extract and push metadata
    process_recipes()


